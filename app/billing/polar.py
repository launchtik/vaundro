"""Polar (merchant of record): checkouts, the customer portal, and webhooks.

Built from Polar's public API docs (polar.sh/docs, read 13 Dec 2026) and not yet tried
against a real Polar account. Check in Polar's sandbox before taking real payments:
the webhook signature scheme, that checkout ``metadata`` reaches the subscription, and
the customer-session response field.

- Checkout: ``POST /v1/checkouts/`` with the plan's product, ``external_customer_id`` (our
  user id) and ``metadata.vaundro_workspace_id``; the customer is sent to the returned ``url``.
- Customer portal (change plan, card, cancel, invoices): ``POST /v1/customer-sessions/``,
  then send the customer to ``customer_portal_url``.
- Webhooks: every ``subscription.*`` event carries the whole subscription, so the handler
  copies its current state (status, plan, period end) instead of acting on the event name.
  Events can arrive out of order and more than once: ``modified_at`` and the webhook-id
  make that harmless.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, billing
from app.config import get_settings
from app.models import BillingSubscription, BillingWebhookEvent, User, Workspace

log = logging.getLogger(__name__)

API = {"sandbox": "https://sandbox-api.polar.sh", "production": "https://api.polar.sh"}
TOLERANCE_SECONDS = 300  # Polar: reject timestamps more than 5 minutes from our clock


class PolarError(Exception):
    pass


class WebhookError(Exception):
    pass


# --- API calls ----------------------------------------------------------------------------------

def _urlopen(method: str, url: str, token: str, payload: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "vaundro"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read()[:500].decode(errors="replace")
        log.warning("Polar %s %s failed: %s %s", method, url, e.code, detail)
        raise PolarError(f"Polar answered {e.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        log.warning("Polar %s %s failed: %s", method, url, e)
        raise PolarError("Polar could not be reached") from None


# Tests replace this with a fake.
send: Callable[[str, str, str, dict], dict] = _urlopen


def _call(method: str, path: str, payload: dict) -> dict:
    s = get_settings()
    if not s.polar_access_token:
        raise PolarError("POLAR_ACCESS_TOKEN is not set")
    base = API.get(s.polar_server)
    if base is None:
        raise PolarError("POLAR_SERVER must be sandbox or production")
    return send(method, base + path, s.polar_access_token.get_secret_value(), payload)


def create_checkout(plan_key: str, ws: Workspace, user: User, success_url: str, return_url: str, *,
                    interval: str = "month", launch_offer: bool = False) -> str:
    """Start a Polar checkout for one plan and return the URL to send the customer to.

    With ``launch_offer``, the plan's launch discount for that interval is applied and the customer
    can't swap it for a code. The free trial happens in Vaundro before checkout (HOSTED_TRIAL_DAYS),
    so a trial set on the Polar product is switched off here: nobody gets two."""
    product = billing.product_for(plan_key, interval)
    if product is None:
        raise PolarError(f"no Polar product is set for the {plan_key} plan ({interval})")
    payload: dict[str, Any] = {
        "products": [product],
        "success_url": success_url,
        "return_url": return_url,
        "external_customer_id": str(user.id),
        "customer_email": user.email,
        "allow_trial": False,
        "metadata": {"vaundro_workspace_id": str(ws.id), "vaundro_user_id": str(user.id)},
    }
    discount = billing.launch_discounts(interval).get(plan_key) if launch_offer else None
    if discount:
        payload["discount_id"] = discount
        payload["allow_discount_codes"] = False
    out = _call("POST", "/v1/checkouts/", payload)
    url = out.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise PolarError("Polar's checkout had no link")
    return url


def portal_url(sub: BillingSubscription) -> str:
    """A short-lived link to Polar's customer portal for the person who pays for ``sub``."""
    if not sub.polar_customer_id:
        raise PolarError("this subscription has no Polar customer yet")
    out = _call("POST", "/v1/customer-sessions/", {"customer_id": sub.polar_customer_id})
    url = out.get("customer_portal_url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise PolarError("Polar's customer session had no link")
    return url


# --- webhooks -------------------------------------------------------------------------------------

def verify(body: bytes, headers: Any, secret: str, now: float | None = None) -> None:
    """Check a webhook's signature (Standard Webhooks: HMAC-SHA256 of ``id.timestamp.body``).

    Polar has two kinds of endpoint secret. Endpoints made from 8 Sep 2026 use Standard
    Webhooks keys (the base64 after ``whsec_``); older ones use the UTF-8 bytes of the whole
    ``whsec_...`` string. Both are tried, as Polar's own SDKs do.
    """
    msg_id, ts, sigs = (headers.get("webhook-id"), headers.get("webhook-timestamp"),
                        headers.get("webhook-signature"))
    if not (msg_id and ts and sigs):
        raise WebhookError("missing webhook headers")
    try:
        ts_n = int(ts)
    except ValueError:
        raise WebhookError("bad webhook timestamp") from None
    if abs((now if now is not None else time.time()) - ts_n) > TOLERANCE_SECONDS:
        raise WebhookError("webhook timestamp too old or in the future")
    keys = []
    if secret.startswith("whsec_"):
        try:
            keys.append(base64.b64decode(secret[len("whsec_"):], validate=True))
        except ValueError:
            pass
    keys.append(secret.encode())
    signed = f"{msg_id}.{ts}.".encode() + body
    expected = [base64.b64encode(hmac.new(k, signed, hashlib.sha256).digest()).decode() for k in keys]
    for part in sigs.split():
        version, _, value = part.partition(",")
        if version == "v1" and any(hmac.compare_digest(value, e) for e in expected):
            return
    raise WebhookError("signature does not match")


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def apply_subscription(db: Session, data: dict) -> str:
    """Copy a subscription's current state from a webhook into billing_subscriptions. Returns what happened.

    The caller commits."""
    sid = data.get("id")
    if not isinstance(sid, str) or not sid:
        return "ignored: no subscription id"
    # Fields of an unexpected type are treated as missing (a 500 would make Polar retry forever).
    product_id = _str(data.get("product_id")) or _str(_obj(data.get("product")).get("id"))
    plan = billing.product_ids().get(product_id)
    interval = billing.product_interval(product_id)
    discount_id = _str(data.get("discount_id")) or _str(_obj(data.get("discount")).get("id"))
    founding = bool(discount_id) and discount_id in billing.launch_discount_ids()
    modified = _when(data.get("modified_at")) or _when(data.get("created_at"))
    metadata = _obj(data.get("metadata"))
    customer = _obj(data.get("customer"))

    sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == sid))
    before = (sub.plan, sub.status, sub.cancel_at_period_end) if sub else None
    if sub is None:
        if plan is None:
            log.warning("Polar subscription %s is for product %s, which is not a Vaundro plan", sid, product_id)
            return "ignored: not a Vaundro product"
        user_id = _uuid(metadata.get("vaundro_user_id")) or _uuid(customer.get("external_id"))
        if user_id is not None and db.get(User, user_id) is None:
            user_id = None
        sub = BillingSubscription(polar_subscription_id=sid, plan=plan, status=_str(data.get("status")) or "",
                                  user_id=user_id)
        db.add(sub)
    elif sub.polar_modified_at and modified and modified < sub.polar_modified_at:
        return "ignored: older than what we have"
    elif plan is not None:
        sub.plan = plan  # changed plan in Polar's customer portal

    if interval is not None:
        sub.billing_interval = interval
    if founding:
        sub.founding = True  # never unset: it took one of the launch offer's places
    sub.status = _str(data.get("status")) or sub.status
    sub.polar_customer_id = _str(data.get("customer_id")) or _str(customer.get("id")) or sub.polar_customer_id
    sub.current_period_start = _when(data.get("current_period_start"))
    sub.current_period_end = _when(data.get("current_period_end"))
    sub.cancel_at_period_end = bool(data.get("cancel_at_period_end"))
    sub.ended_at = _when(data.get("ended_at"))
    sub.polar_modified_at = modified or sub.polar_modified_at
    db.flush()

    outcome = "updated" if before else "created"
    ws_id = _uuid(metadata.get("vaundro_workspace_id"))
    ws = db.get(Workspace, ws_id) if ws_id else None
    if ws is not None and ws.billing_subscription_id != sub.id:
        current = db.get(BillingSubscription, ws.billing_subscription_id) if ws.billing_subscription_id else None
        if current is not None and sub.status in billing.NEVER_STARTED_STATUSES:
            # An unpaid checkout doesn't replace the plan the workspace had (ended or not); it is linked
            # once Polar reports it paid.
            outcome += ", not linked yet (first payment not through)"
        elif (current is None or not billing.subscription_pays(current)
                or ws.id not in billing.covered_workspace_ids(db, current)):
            ws.billing_subscription_id = sub.id
            outcome += ", linked to workspace"
        else:
            # Paid twice for one workspace (two tabs, two owners). Keep the first; the owner
            # sees both on the billing page and can cancel one in Polar's portal.
            log.warning("workspace %s already has a paying subscription; %s not linked", ws.id, sid)
            outcome += ", not linked (workspace already has a plan)"

    after = (sub.plan, sub.status, sub.cancel_at_period_end)
    from app.billing import notices  # email to the owners; a no-op without email set up
    if sub.status in billing.GRACE_STATUSES and (before is None or before[1] not in billing.GRACE_STATUSES):
        notices.payment_failed(db, sub)
    if after != before:
        from app.billing import ratelimit
        ratelimit.forget()  # API and MCP limits follow the new plan from the next request, not a minute later
        # People paused after a move to a smaller plan get their role back when the new plan has room.
        for w in db.scalars(select(Workspace).where(Workspace.id.in_(billing.covered_workspace_ids(db, sub)))):
            billing.record_role_changes(db, w, billing.restore_paused(db, w), paused=False, actor_email="Polar")
        notices.plan_changed(db, sub, before)
        linked = db.scalars(select(Workspace).where(Workspace.billing_subscription_id == sub.id)).all()
        for w in linked:
            audit.record(db, "billing.changed", actor_email="Polar", workspace_id=w.id,
                         target=billing.PLANS[sub.plan].name, status=sub.status,
                         cancel_at_period_end=sub.cancel_at_period_end or None)
    return outcome


def handle_webhook(db: Session, body: bytes, headers: Any) -> str:
    """Verify and apply one webhook delivery. Raises WebhookError if it isn't from Polar."""
    secret = get_settings().polar_webhook_secret
    if secret is None:
        raise WebhookError("POLAR_WEBHOOK_SECRET is not set")
    verify(body, headers, secret.get_secret_value())
    try:
        event = json.loads(body)
    except ValueError:
        raise WebhookError("body is not JSON") from None
    if not isinstance(event, dict):
        raise WebhookError("body is not a JSON object")
    msg_id = headers.get("webhook-id")
    if db.get(BillingWebhookEvent, msg_id) is not None:
        return "duplicate"
    etype = str(event.get("type") or "")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    outcome = "ignored"
    if etype.startswith("subscription."):
        outcome = apply_subscription(db, data)
    db.add(BillingWebhookEvent(id=msg_id, event_type=etype[:100],
                               polar_subscription_id=_str(data.get("id")) if etype.startswith("subscription.") else None))
    db.commit()
    return outcome

"""Polar (merchant of record): checkouts, the customer portal, and webhooks.

Built from Polar's public API docs (polar.sh/docs, read 13 Dec 2026) and not yet tried
against a real Polar account. Check in Polar's sandbox before taking real payments:
the webhook signature scheme, that checkout ``metadata`` reaches the subscription, and
the customer-session response field.

- Checkout: ``POST /v1/checkouts/`` with the plan's product, ``external_customer_id`` (our
  user id) and ``metadata.vaundro_workspace_id``; the customer is sent to the returned ``url``.
- Customer portal (change plan, card, cancel, invoices): ``POST /v1/customer-sessions/``,
  then send the customer to ``customer_portal_url``.
- Cancel and undo cancel inside Vaundro (account center, step 36): ``PATCH /v1/subscriptions/{id}`` with
  ``cancel_at_period_end``; a plan change with ``product_id`` (``change_plan``); payments from ``order.*`` webhooks, and each order's invoice from
  ``GET``/``POST /v1/orders/{id}/invoice``. Read in Polar's API reference (polar.sh/docs/api-reference) on 18 Dec 2026; unverified
  against a real account until the sandbox test (master plan step 16).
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
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, billing
from app.config import get_settings
from app.models import BillingOrder, BillingSubscription, BillingWebhookEvent, User, Workspace

log = logging.getLogger(__name__)

API = {"sandbox": "https://sandbox-api.polar.sh", "production": "https://api.polar.sh"}
TOLERANCE_SECONDS = 300  # Polar: reject timestamps more than 5 minutes from our clock


class PolarError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # Polar's HTTP status, when it answered at all


class WebhookError(Exception):
    pass


# --- API calls ----------------------------------------------------------------------------------

def _urlopen(method: str, url: str, token: str, payload: dict | None) -> dict:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": "vaundro"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(),
                                 method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read()[:500].decode(errors="replace")
        log.warning("Polar %s %s failed: %s %s", method, url, e.code, detail)
        raise PolarError(f"Polar answered {e.code}", e.code) from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        log.warning("Polar %s %s failed: %s", method, url, e)
        raise PolarError("Polar could not be reached") from None


# Tests replace this with a fake.
send: Callable[[str, str, str, dict | None], dict] = _urlopen


def _call(method: str, path: str, payload: dict | None = None) -> dict:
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


def checkout_status(checkout_id: str, ws: Workspace) -> str | None:
    """Polar's status for one of ``ws``'s checkouts: open, expired, confirmed, succeeded or failed.

    None when Polar doesn't know it or it was started for another workspace (the id comes from the address)."""
    if not checkout_id.replace("_", "").replace("-", "").isalnum() or len(checkout_id) > 100:
        return None
    out = _call("GET", f"/v1/checkouts/{checkout_id}")
    if _str(_obj(out.get("metadata")).get("vaundro_workspace_id")) != str(ws.id):
        return None
    return _str(out.get("status"))


def portal_url(sub: BillingSubscription) -> str:
    """A short-lived link to Polar's customer portal for the person who pays for ``sub``."""
    if not sub.polar_customer_id:
        raise PolarError("this subscription has no Polar customer yet")
    out = _call("POST", "/v1/customer-sessions/", {"customer_id": sub.polar_customer_id})
    url = out.get("customer_portal_url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise PolarError("Polar's customer session had no link")
    return url


# Reasons Polar records for a cancellation (its ``customer_cancellation_reason``), in the order the cancel page
# shows them. Optional: the payer can leave it empty.
CANCEL_REASONS = {
    "too_expensive": "It costs too much",
    "missing_features": "It's missing something we need",
    "unused": "We aren't using it enough",
    "switched_service": "We moved to another tool",
    "too_complex": "It's too hard to use",
    "low_quality": "It doesn't work well enough",
    "customer_service": "Support didn't help",
    "other": "Something else",
}


def set_cancel(db: Session, sub: BillingSubscription, cancel: bool, reason: str | None = None,
               comment: str | None = None) -> str:
    """Cancel ``sub`` at the end of its billing period, or undo that, through Polar's API
    (``PATCH /v1/subscriptions/{id}`` with ``cancel_at_period_end``). Polar answers with the subscription,
    which is applied here at once, so the billing page is right before the webhook arrives. The caller commits.

    Never revokes (ends the plan at once): a cancelled plan keeps working until the period it was paid for ends."""
    payload: dict[str, Any] = {"cancel_at_period_end": bool(cancel)}
    if cancel and reason in CANCEL_REASONS:
        payload["customer_cancellation_reason"] = reason
    if cancel and comment and comment.strip():
        payload["customer_cancellation_comment"] = comment.strip()[:1000]
    out = _call("PATCH", f"/v1/subscriptions/{sub.polar_subscription_id}", payload)
    if isinstance(out, dict) and out.get("id") == sub.polar_subscription_id:
        return apply_subscription(db, out)
    sub.cancel_at_period_end = bool(cancel)  # Polar said yes; its webhook brings the rest
    return "updated"


def change_plan(db: Session, sub: BillingSubscription, plan_key: str, interval: str) -> dict | None:
    """Move ``sub`` to another plan or billing interval through Polar's API (``PATCH /v1/subscriptions/{id}``
    with ``product_id``). Polar settles the price difference by the organization's proration setting, the same as
    a change in its portal; a charge that fails leaves the subscription as it was and Polar answers an error.

    Polar's answer is applied at once, through the webhook code, so notices, paused editors, shared links and
    API limits follow straight away. If the answer isn't the subscription, nothing is changed here: the
    webhook brings it (changing ``sub.plan`` here first would hide the change from that webhook). Returns
    Polar's answer when it was the subscription, else None. The caller commits, then runs
    ``match_launch_discount`` on the answer."""
    product = billing.product_for(plan_key, interval)
    if product is None:
        raise PolarError(f"no Polar product is set for the {plan_key} plan ({interval})")
    out = _call("PATCH", f"/v1/subscriptions/{sub.polar_subscription_id}", {"product_id": product})
    if isinstance(out, dict) and out.get("id") == sub.polar_subscription_id:
        apply_subscription(db, out)
        return out
    return None


class InvoiceNotReady(Exception):
    """Polar can't give a link to this order's invoice now; ``str(e)`` says why, for the payer."""


def invoice_url(db: Session, order: BillingOrder) -> str:
    """A short-lived link to the PDF invoice for one order.

    Polar serves an invoice only once it has been made (``GET /v1/orders/{id}/invoice`` is 404 before), and
    makes one on request (``POST``, 202, a few seconds). A made invoice is final, and Polar refuses to make one
    without the payer's billing name and address (422) or for an order that isn't eligible (409). So: GET; on 404,
    ask Polar to make it and raise InvoiceNotReady("being made"); ``order.updated`` with
    ``is_invoice_generated`` arrives when it's done. The caller commits."""
    try:
        out = _call("GET", f"/v1/orders/{order.polar_order_id}/invoice")
    except PolarError as e:
        if e.status != 404:
            raise
        try:
            _call("POST", f"/v1/orders/{order.polar_order_id}/invoice")
        except PolarError as e2:
            if e2.status == 422:
                raise InvoiceNotReady(
                    "Polar needs your billing name and address before it can make the invoice. Add them under "
                    "Manage billing, then try again. An invoice can't be changed once it's made.") from None
            if e2.status == 409:
                raise InvoiceNotReady("Polar doesn't make an invoice for this payment.") from None
            raise
        raise InvoiceNotReady("Polar is making the invoice. It's usually ready within a minute: "
                              "try again then.") from None
    url = out.get("url") if isinstance(out, dict) else None
    if not isinstance(url, str) or not url.startswith("https://"):
        raise PolarError("Polar's invoice had no link")
    order.invoice_ready = True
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
    amount = data.get("amount")
    if isinstance(amount, int) and not isinstance(amount, bool) and amount >= 0:
        sub.amount = amount
        sub.currency = (_str(data.get("currency")) or sub.currency or "usd")[:10].lower()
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
        from app import report_shares  # links to reports stop when the plan no longer includes sharing
        for w in linked:
            report_shares.sweep(db, w)
            audit.record(db, "billing.changed", actor_email="Polar", workspace_id=w.id,
                         target=billing.PLANS[sub.plan].name, status=sub.status,
                         cancel_at_period_end=sub.cancel_at_period_end or None)
    return outcome


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def apply_order(db: Session, data: dict) -> str:
    """Copy an order's current state from an ``order.*`` webhook into billing_orders. Returns what happened.

    Keeps only what the payments list shows: amounts, currency, status, the reason, the invoice number and
    whether the invoice exists. Orders that aren't for a Vaundro subscription we know are kept too (they may
    arrive before the subscription's own webhook) and linked once it does. The caller commits."""
    oid = _str(data.get("id"))
    if oid is None:
        return "ignored: no order id"
    modified = _when(data.get("modified_at")) or _when(data.get("created_at"))
    order = db.scalar(select(BillingOrder).where(BillingOrder.polar_order_id == oid))
    if order is None:
        order = BillingOrder(polar_order_id=oid, status="")
        db.add(order)
        outcome = "order created"
    elif order.polar_modified_at and modified and modified < order.polar_modified_at:
        return "ignored: older than what we have"
    else:
        outcome = "order updated"
    sid = _str(data.get("subscription_id")) or _str(_obj(data.get("subscription")).get("id"))
    order.polar_subscription_id = sid or order.polar_subscription_id
    if order.polar_subscription_id:
        sub = db.scalar(select(BillingSubscription).where(
            BillingSubscription.polar_subscription_id == order.polar_subscription_id))
        order.billing_subscription_id = sub.id if sub else order.billing_subscription_id
    order.status = (_str(data.get("status")) or order.status or "pending")[:40]
    order.billing_reason = (_str(data.get("billing_reason")) or order.billing_reason or "")[:40] or None
    total = data.get("total_amount", data.get("amount"))
    if isinstance(total, int) and not isinstance(total, bool):
        order.total_amount = total
    order.refunded_amount = _int(data.get("refunded_amount")) or order.refunded_amount or 0
    order.currency = (_str(data.get("currency")) or order.currency or "usd")[:10].lower()
    order.invoice_number = (_str(data.get("invoice_number")) or order.invoice_number or "")[:80] or None
    order.invoice_ready = bool(data.get("is_invoice_generated")) or bool(order.invoice_ready)
    order.ordered_at = _when(data.get("created_at")) or order.ordered_at
    order.polar_modified_at = modified or order.polar_modified_at
    db.flush()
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
        # An order that came first is linked now that its subscription exists.
        if (sid := _str(data.get("id"))) and (sub := db.scalar(select(BillingSubscription).where(
                BillingSubscription.polar_subscription_id == sid))):
            for o in db.scalars(select(BillingOrder).where(BillingOrder.polar_subscription_id == sid,
                                                           BillingOrder.billing_subscription_id.is_(None))):
                o.billing_subscription_id = sub.id
    elif etype.startswith("order."):
        outcome = apply_order(db, data)
    if outcome != "ignored":
        db.flush()
        from app import onboarding
        onboarding.note_paid(db)  # the conversion funnel's "paid" step (app/funnel.py)
    db.add(BillingWebhookEvent(id=msg_id, event_type=etype[:100],
                               polar_subscription_id=_str(data.get("id")) if etype.startswith("subscription.") else None))
    db.commit()
    if etype.startswith("subscription."):
        outcome += match_launch_discount(db, data)
    return outcome


ACTIVE_FOR_DISCOUNT = {"active", "trialing", "past_due"}


def match_launch_discount(db: Session, data: dict, now: datetime | None = None) -> str:
    """Keep a founding customer on the launch price of the plan they are on now.

    Polar keeps a subscription's discount when its product changes, and the launch discounts are fixed
    amounts per plan, so a founding Starter customer moving to Team would pay $79 (Team's $89 less
    Starter's $10) instead of Team's $59 launch price. Decided 18 Dec 2026: they get the new plan's launch
    price. So when a founding subscription's discount isn't the launch discount for its plan and interval,
    it is swapped through ``PATCH /v1/subscriptions/{id}`` (Polar applies it from the next charge). Only while
    the launch price still applies (the first LAUNCH_MONTHS months). Polar's webhook for the change then
    carries the right discount, so this runs once. A subscription with no discount left is never given one. A failure is logged and never fails the webhook."""
    from app import ops

    sid = _str(data.get("id"))
    if not sid or _str(data.get("status")) not in ACTIVE_FOR_DISCOUNT or data.get("ended_at"):
        return ""
    sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == sid))
    if sub is None or not sub.founding or not ops.launch_price_applies(sub, now or datetime.now(timezone.utc)):
        return ""
    product_id = _str(data.get("product_id")) or _str(_obj(data.get("product")).get("id"))
    plan = billing.product_ids().get(product_id)
    interval = billing.product_interval(product_id)
    want = billing.launch_discounts(interval or "month").get(plan) if plan else None
    have = _str(data.get("discount_id")) or _str(_obj(data.get("discount")).get("id"))
    # Only replace one launch discount with another. No discount means Polar's 12 months ran out (or it
    # was taken off on purpose): adding one then would start a new 12 months.
    if not want or want == have or have not in billing.launch_discount_ids():
        return ""
    try:
        _call("PATCH", f"/v1/subscriptions/{sid}", {"discount_id": want})
    except PolarError as e:
        log.warning("could not move founding subscription %s to the %s launch discount: %s", sid, plan, e)
        return ", launch discount not swapped (Polar error)"
    log.info("founding subscription %s moved to the %s %s launch discount", sid, plan, interval)
    return f", launch discount swapped to {plan}"

"""Hosted plans (HOSTED=true): plan limits, read-only workspaces, Polar checkout and webhooks.

Polar is never called: ``polar.send`` is replaced by a fake that records requests.
"""
import base64
import hashlib
import hmac
import itertools
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import billing
from app.billing import polar
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, BillingSubscription, User, Workspace
from tests.conftest import MAIN_EMAIL

SECRET = "whsec_" + base64.b64encode(b"a test secret for the webhook endpoint").decode()
PRODUCTS = {"starter": "prod-starter", "team": "prod-team", "business": "prod-business",
            "starter_yearly": "prod-starter-y", "team_yearly": "prod-team-y", "business_yearly": "prod-business-y"}
DISCOUNTS = {"starter": "disc-starter", "team": "disc-team", "business": "disc-business",
             "starter_yearly": "disc-starter-y", "team_yearly": "disc-team-y", "business_yearly": "disc-business-y"}
_n = itertools.count()


@pytest.fixture
def hosted(monkeypatch, client):
    s = get_settings()
    monkeypatch.setattr(s, "hosted", True)
    monkeypatch.setattr(s, "hosted_trial_days", 0)
    monkeypatch.setattr(s, "polar_product_starter", PRODUCTS["starter"])
    monkeypatch.setattr(s, "polar_product_team", PRODUCTS["team"])
    monkeypatch.setattr(s, "polar_product_business", PRODUCTS["business"])
    # Most billing tests run every plan through checkout; the Contact us rule has its own tests.
    monkeypatch.setattr(s, "contact_plans", "")
    from pydantic import SecretStr
    monkeypatch.setattr(s, "polar_access_token", SecretStr("polar_oat_test"))
    monkeypatch.setattr(s, "polar_webhook_secret", SecretStr(SECRET))
    calls = []

    def fake_send(method, url, token, payload):
        calls.append((method, url, token, payload))
        if url.endswith("/v1/checkouts/"):
            return {"id": "chk_1", "url": "https://sandbox.polar.sh/checkout/chk_1"}
        if url.endswith("/v1/customer-sessions/"):
            return {"customer_portal_url": "https://sandbox.polar.sh/portal/abc"}
        raise AssertionError(url)

    monkeypatch.setattr(polar, "send", fake_send)
    return calls


def new_ws(c, name=None):
    slug = name or f"bill-{next(_n)}"
    r = c.post("/api/v1/workspaces", json={"name": slug, "slug": slug})
    assert r.status_code == 201, r.text
    return r.json()


def signed_headers(body: bytes, msg_id=None, ts=None, secret=SECRET, standard=True):
    msg_id = msg_id or f"msg_{uuid.uuid4().hex}"
    ts = str(int(ts if ts is not None else time.time()))
    key = base64.b64decode(secret[len("whsec_"):]) if standard else secret.encode()
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"webhook-id": msg_id, "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}",
            "content-type": "application/json"}


def sub_event(ws_id=None, *, sid=None, plan="team", status="active", modified=None, cancel=False,
              user_id=None, etype="subscription.updated", period_end=None, period_start=None):
    modified = modified or datetime.now(timezone.utc)
    data = {
        "id": sid or f"sub_{uuid.uuid4().hex[:12]}", "status": status, "product_id": PRODUCTS[plan],
        "customer_id": "cus_1", "customer": {"id": "cus_1", "external_id": user_id},
        "current_period_end": (period_end or datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
        **({"current_period_start": period_start.isoformat()} if period_start else {}),
        "cancel_at_period_end": cancel, "ended_at": None, "modified_at": modified.isoformat(),
        "metadata": {"vaundro_workspace_id": ws_id, "vaundro_user_id": user_id} if ws_id else {},
    }
    return {"type": etype, "timestamp": modified.isoformat(), "data": data}


def send_webhook(c, event, **kw):
    body = json.dumps(event).encode()
    return c.post("/billing/polar/webhook", content=body, headers=signed_headers(body, **kw))


def main_user_id():
    from app.models import User
    with SessionLocal() as db:
        return str(db.scalar(select(User.id).where(User.email == MAIN_EMAIL)))


def put_on_plan(c, ws_id, plan="team", **kw):
    ev = sub_event(ws_id, plan=plan, user_id=main_user_id(), **kw)
    r = send_webhook(c, ev)
    assert r.status_code == 202, r.text
    return ev["data"]["id"]


# --- off by default --------------------------------------------------------------------------------

def test_off_by_default(client):
    ws = new_ws(client)
    assert client.get(f"/w/{ws['slug']}/billing").status_code == 404
    assert client.post("/billing/polar/webhook", content=b"{}").status_code == 404
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    page = client.get(f"/w/{ws['slug']}").text
    assert "Billing" not in page and "plan-bar" not in page


def test_demo_mode_never_hosted(monkeypatch, hosted):
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    assert not billing.enabled()


# --- no plan: read-only ----------------------------------------------------------------------------

def test_new_workspace_is_read_only_until_it_has_a_plan(client, hosted):
    ws = new_ws(client)
    r = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"})
    assert r.status_code == 402 and "doesn't have a plan" in r.json()["detail"]
    assert client.get(f"/api/v1/workspaces/{ws['id']}/projects").status_code == 200  # reads still work
    page = client.get(f"/w/{ws['slug']}")
    assert "read-only" in page.text and f"/w/{ws['slug']}/billing" in page.text
    assert 'action="/w/' + ws["slug"] + '/projects"' not in page.text  # edit controls hidden
    # a web form post goes back with a message instead of saving
    r = client.post(f"/w/{ws['slug']}/projects", data={"name": "x"}, follow_redirects=False,
                    headers={"referer": f"http://testserver/w/{ws['slug']}"})
    assert r.status_code == 303 and "Not%20saved" in r.headers["location"]


def test_web_create_workspace_goes_to_billing(client, hosted):
    r = client.post("/workspaces", data={"name": f"Fresh {next(_n)}"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/billing")
    page = client.get(r.headers["location"])
    assert page.status_code == 200
    for name in ("Choose Starter", "Choose Team", "Choose Business", "$29 <small>a month", "$89 <small>a month", "$199 <small>a month"):
        assert name in page.text
    # yearly plans and the launch offer only show when their Polar products/discounts are set
    assert "a year" not in page.text and "Founding" not in page.text and "yearly" not in page.text


def test_billing_page_owners_only(client, hosted, new_client):
    ws = new_ws(client)
    put_on_plan(client, ws["id"])
    other = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": other.email, "role": "editor"})
    assert other.get(f"/w/{ws['slug']}/billing").status_code == 403


def test_trial_days(client, hosted, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    assert "Free trial until" in client.get(f"/w/{ws['slug']}").text


def test_trial_is_once_per_person(client, hosted, monkeypatch, new_client):
    # else a new workspace every fortnight, with the last one's export imported, would never need a plan
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    new_ws(client)
    second = new_ws(client)
    assert client.post(f"/api/v1/workspaces/{second['id']}/projects", json={"name": "p"}).status_code == 402
    r = client.post("/workspaces", data={"name": "Third try"}, follow_redirects=False)
    assert r.headers["location"].endswith("/billing")  # the web form sends them to pick a plan
    other = new_client()  # someone else still gets their own trial
    ws = new_ws(other)
    assert other.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201


# --- checkout and portal ----------------------------------------------------------------------------

def test_checkout_sends_owner_to_polar(client, hosted):
    ws = new_ws(client)
    r = client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "https://sandbox.polar.sh/checkout/chk_1"
    method, url, token, payload = hosted[-1]
    assert (method, url, token) == ("POST", "https://sandbox-api.polar.sh/v1/checkouts/", "polar_oat_test")
    assert payload["products"] == ["prod-team"]
    assert payload["metadata"]["vaundro_workspace_id"] == ws["id"]
    assert payload["external_customer_id"] == main_user_id() and payload["customer_email"] == MAIN_EMAIL
    assert payload["success_url"].endswith(f"/w/{ws['slug']}/billing/welcome?checkout_id={{CHECKOUT_ID}}")
    assert client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "gold"},
                       follow_redirects=False).headers["location"].split("&ms=")[0].endswith("Pick%20one%20of%20the%20plans.")


def _checkout_reply(monkeypatch, hosted_send, ws_id, status):
    def fake(method, url, token, payload):
        if method == "GET" and "/v1/checkouts/" in url:
            return {"id": url.rsplit("/", 1)[1], "status": status, "metadata": {"vaundro_workspace_id": ws_id}}
        return hosted_send(method, url, token, payload)
    monkeypatch.setattr(polar, "send", fake)


def test_welcome_page_waits_for_the_webhook_then_confirms(client, hosted, monkeypatch):
    ws = new_ws(client)
    _checkout_reply(monkeypatch, polar.send, ws["id"], "succeeded")
    page = client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1")
    assert page.status_code == 200 and "Confirming your payment" in page.text
    assert 'http-equiv="refresh"' in page.text and "checkout_id=chk_1&amp;n=1" in page.text
    # after about a minute it stops reloading and says so
    page = client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1&n=20")
    assert "Still waiting for Polar" in page.text and 'http-equiv="refresh"' not in page.text
    put_on_plan(client, ws["id"], plan="team")
    page = client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1&n=3")
    assert "You're on Team" in page.text and "$89 a month" in page.text and "Next payment" in page.text
    assert 'http-equiv="refresh"' not in page.text
    assert f'href="/w/{ws["slug"]}/members"' in page.text and "Polar emails" in page.text


def test_welcome_page_failed_or_unfinished_checkout(client, hosted, monkeypatch):
    ws = new_ws(client)
    send = polar.send
    _checkout_reply(monkeypatch, send, ws["id"], "failed")
    assert "didn't go through" in client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1").text
    _checkout_reply(monkeypatch, send, ws["id"], "open")
    assert "isn't finished" in client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1").text
    # a checkout of another workspace tells nothing about this one: keep waiting
    _checkout_reply(monkeypatch, send, str(uuid.uuid4()), "failed")
    assert "Confirming" in client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1").text


def test_welcome_page_polar_down_keeps_waiting(client, hosted, monkeypatch):
    ws = new_ws(client)
    assert "Confirming" in client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=bad/../id").text
    assert len(hosted) == 0  # an odd id is never sent to Polar

    def down(*a):
        raise polar.PolarError("unreachable")
    monkeypatch.setattr(polar, "send", down)
    assert "Confirming" in client.get(f"/w/{ws['slug']}/billing/welcome?checkout_id=chk_1").text


def test_welcome_page_owners_only(client, hosted, new_client):
    ws = new_ws(client)
    put_on_plan(client, ws["id"])
    other = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": other.email, "role": "editor"})
    assert other.get(f"/w/{ws['slug']}/billing/welcome").status_code == 403
    assert new_client().get(f"/w/{ws['slug']}/billing/welcome").status_code == 404


def test_checkout_refused_when_polar_not_configured(client, hosted, monkeypatch):
    monkeypatch.setattr(get_settings(), "polar_product_business", None)
    ws = new_ws(client)
    assert "Payments aren" in client.get(f"/w/{ws['slug']}/billing").text
    r = client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team"}, follow_redirects=False)
    assert "sandbox.polar.sh" not in r.headers["location"]


def test_portal_for_the_payer_only(client, hosted, new_client):
    ws = new_ws(client)
    put_on_plan(client, ws["id"])
    r = client.post(f"/w/{ws['slug']}/billing/portal", follow_redirects=False)
    assert r.headers["location"] == "https://sandbox.polar.sh/portal/abc"
    assert hosted[-1][3] == {"customer_id": "cus_1"}
    co = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": co.email, "role": "owner"})
    r = co.post(f"/w/{ws['slug']}/billing/portal", follow_redirects=False)
    assert "Only%20the%20person%20who%20pays" in r.headers["location"]


# --- webhooks ---------------------------------------------------------------------------------------

def test_webhook_signature_checks(client, hosted):
    body = json.dumps(sub_event()).encode()
    assert client.post("/billing/polar/webhook", content=body).status_code == 400  # no headers
    h = signed_headers(body)
    h["webhook-signature"] = "v1," + base64.b64encode(b"x" * 32).decode()
    assert client.post("/billing/polar/webhook", content=body, headers=h).status_code == 400
    old = signed_headers(body, ts=time.time() - 3600)
    assert client.post("/billing/polar/webhook", content=body, headers=old).status_code == 400
    # changing the body after signing
    h = signed_headers(body)
    assert client.post("/billing/polar/webhook", content=body + b" ", headers=h).status_code == 400
    # Polar's older secrets: the key is the whole whsec_ string
    assert client.post("/billing/polar/webhook", content=body,
                       headers=signed_headers(body, standard=False)).status_code == 202


def test_webhook_links_plan_and_unlocks(client, hosted):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team", etype="subscription.created")
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "Team" in page and "Active" in page and "Manage billing" in page
    with SessionLocal() as db:
        sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == sid))
        assert sub.plan == "team" and sub.status == "active" and str(sub.user_id) == main_user_id()
        assert db.get(Workspace, ws["id"]).billing_subscription_id == sub.id
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "billing.changed",
                                                  AuditEvent.workspace_id == ws["id"])) is not None


def test_webhook_duplicates_and_late_events(client, hosted):
    ws = new_ws(client)
    now = datetime.now(timezone.utc)
    ev = sub_event(ws["id"], user_id=main_user_id(), modified=now)
    body = json.dumps(ev).encode()
    h = signed_headers(body)
    assert client.post("/billing/polar/webhook", content=body, headers=h).json()["outcome"].startswith("created")
    assert client.post("/billing/polar/webhook", content=body, headers=signed_headers(body, msg_id=h["webhook-id"])
                       ).json()["outcome"] == "duplicate"
    late = sub_event(ws["id"], sid=ev["data"]["id"], status="incomplete", modified=now - timedelta(minutes=5))
    assert send_webhook(client, late).json()["outcome"] == "ignored: older than what we have"
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201


def test_only_a_repeated_delivery_counts_as_a_duplicate(client, hosted, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    from app.billing import web as billing_web

    def clash(db, body, headers):
        raise IntegrityError("INSERT", {}, Exception("some other unique row"))
    monkeypatch.setattr(polar, "handle_webhook", clash)
    with pytest.raises(IntegrityError):  # a 500, so Polar sends the event again
        billing_web._handle_webhook(b"{}", {"webhook-id": f"msg_{uuid.uuid4().hex}"})
    seen = f"msg_{uuid.uuid4().hex}"
    with SessionLocal() as db:
        from app.models import BillingWebhookEvent
        db.add(BillingWebhookEvent(id=seen, event_type="subscription.updated"))
        db.commit()
    assert billing_web._handle_webhook(b"{}", {"webhook-id": seen}) == "duplicate"


def test_webhook_ignores_other_products_and_events(client, hosted):
    ev = sub_event()
    ev["data"]["product_id"] = "someone-elses-product"
    assert send_webhook(client, ev).json()["outcome"] == "ignored: not a Vaundro product"
    assert send_webhook(client, {"type": "checkout.created", "data": {"id": "chk_9"}}).json()["outcome"] == "ignored"
    # orders are kept for the payments list (tests/test_account_center.py), even before their subscription
    assert send_webhook(client, {"type": "order.paid", "data": {}}).json()["outcome"] == "ignored: no order id"


def test_cancel_at_period_end_then_revoked(client, hosted):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"])
    send_webhook(client, sub_event(ws["id"], sid=sid, cancel=True, etype="subscription.canceled"))
    page = client.get(f"/w/{ws['slug']}").text
    assert "is cancelled and ends on" in page
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    send_webhook(client, sub_event(ws["id"], sid=sid, status="canceled", etype="subscription.revoked"))
    r = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p2"})
    assert r.status_code == 402 and "plan has ended" in r.json()["detail"]
    # read-only, never deleted: reads, export, the AI key and deleting the workspace still work for the owner
    assert len(client.get(f"/api/v1/workspaces/{ws['id']}/projects").json()) == 1
    assert client.get(f"/api/v1/workspaces/{ws['id']}/export").status_code == 200
    assert client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings", json={"provider": "anthropic"}).status_code == 200
    assert client.get(f"/w/{ws['slug']}/billing").text.count("Choose ") == 3
    assert client.delete(f"/api/v1/workspaces/{ws['id']}", params={"confirm": ws["slug"]}).status_code == 204


def test_a_workspace_whose_plan_renews_is_cancelled_before_it_is_deleted(client, hosted):
    # its Billing page is the only place to cancel the plan: deleting it first would leave Polar charging
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"])
    r = client.delete(f"/api/v1/workspaces/{ws['id']}", params={"confirm": ws["slug"]})
    assert r.status_code == 409 and "Cancel it under Billing" in r.json()["detail"]
    r = client.post(f"/w/{ws['slug']}/delete", data={"confirm": ws["slug"]}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/w/{ws['slug']}/settings")
    send_webhook(client, sub_event(ws["id"], sid=sid, cancel=True, etype="subscription.canceled"))
    assert client.delete(f"/api/v1/workspaces/{ws['id']}", params={"confirm": ws["slug"]}).status_code == 204


def test_past_due_keeps_working(client, hosted):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"])
    send_webhook(client, sub_event(ws["id"], sid=sid, status="past_due", etype="subscription.past_due"))
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    assert "go through. Everything still works" in client.get(f"/w/{ws['slug']}").text


# --- member limits ---------------------------------------------------------------------------------

def test_starter_editor_limit(client, hosted, new_client):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    a, b, c = new_client(), new_client(), new_client()
    for x in (a, b):
        r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": x.email, "role": "editor"}, follow_redirects=False)
        assert "Added" in r.headers["location"].replace("%20", " ")
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": c.email, "role": "editor"}, follow_redirects=False)
    assert "includes 3 editors" in r.headers["location"].replace("%20", " ")
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "editor"}, follow_redirects=False)
    assert r.status_code == 303 and "includes 3 editors" in r.headers["location"].replace("%20", " ")
    # a viewer still gets in: viewers are free
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": c.email, "role": "viewer"}, follow_redirects=False)
    assert "Added" in r.headers["location"].replace("%20", " ")


def test_team_has_no_editor_limit(client, hosted, new_client):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="team")
    for _ in range(11):
        r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": new_client().email, "role": "editor"},
                        follow_redirects=False)
        assert "Added" in r.headers["location"].replace("%20", " ")
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201


def test_billing_page_says_viewers_are_free(client, hosted):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "1 of 3, viewers are free" in page and "Editors" in page


def test_invite_link_refused_when_full(client, hosted, new_client):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    page = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "editor"})
    token = page.text.split("/invite/")[1].split("<")[0].strip()
    # downgrade to Starter, then fill the other two editor seats directly
    send_webhook(client, sub_event(ws["id"], sid=sid, plan="starter"))
    late = new_client()
    for _ in range(2):
        client.post(f"/w/{ws['slug']}/members/invite", data={"email": new_client().email, "role": "editor"})
    r = late.post(f"/invite/{token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/invite/{token}")
    assert "take another editor on its current plan" in late.get(r.headers["location"]).text


def test_downgrade_over_member_limit_is_read_only_until_fixed(client, hosted, new_client):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    a, b, c = new_client(), new_client(), new_client()
    for x in (a, b, c):
        client.post(f"/w/{ws['slug']}/members/invite", data={"email": x.email, "role": "editor"})
    send_webhook(client, sub_event(ws["id"], sid=sid, plan="starter"))
    r = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"})
    assert r.status_code == 402 and "has 4 editors" in r.json()["detail"]
    # owners can still remove people, which makes it writable again
    from app.models import User
    with SessionLocal() as db:
        b_id = db.scalar(select(User.id).where(User.email == b.email))
    client.post(f"/w/{ws['slug']}/members/{b_id}/remove")
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201


# --- Business: up to five workspaces ------------------------------------------------------------------

def test_business_covers_five_workspaces(client, hosted):
    first = new_ws(client)
    put_on_plan(client, first["id"], plan="business")
    others = [new_ws(client) for _ in range(5)]
    for w in others[:4]:
        page = client.get(f"/w/{w['slug']}/billing").text
        assert "Add to my Business plan" in page
        with SessionLocal() as db:
            sub_id = db.get(Workspace, first["id"]).billing_subscription_id
        r = client.post(f"/w/{w['slug']}/billing/use/{sub_id}", follow_redirects=False)
        assert "is%20now%20on%20your%20Business%20plan" in r.headers["location"]
        assert client.post(f"/api/v1/workspaces/{w['id']}/projects", json={"name": "p"}).status_code == 201
    sixth = others[4]
    assert "Add to my Business plan" not in client.get(f"/w/{sixth['slug']}/billing").text
    r = client.post(f"/w/{sixth['slug']}/billing/use/{sub_id}", follow_redirects=False)
    assert "no%20room" in r.headers["location"]
    assert client.post(f"/api/v1/workspaces/{sixth['id']}/projects", json={"name": "p"}).status_code == 402


def test_someone_elses_plan_cannot_be_used(client, hosted, new_client):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="business")
    with SessionLocal() as db:
        sub_id = db.get(Workspace, ws["id"]).billing_subscription_id
    stranger = new_client()
    theirs = new_ws(stranger)
    assert stranger.post(f"/w/{theirs['slug']}/billing/use/{sub_id}", follow_redirects=False).status_code == 404


# --- signature helper --------------------------------------------------------------------------------

def test_verify_rejects_unsigned_versions():
    body = b"{}"
    h = signed_headers(body)
    h["webhook-signature"] = h["webhook-signature"].replace("v1,", "v2,")
    with pytest.raises(polar.WebhookError):
        polar.verify(body, h, SECRET)
    h = signed_headers(body)
    h["webhook-signature"] = "v1,AAAA " + h["webhook-signature"]  # several signatures: any match counts
    polar.verify(body, h, SECRET)


def test_account_with_a_renewing_plan_cannot_be_deleted(hosted, new_client):
    c = new_client()
    ws = new_ws(c)
    from app.models import User
    with SessionLocal() as db:
        uid = str(db.scalar(select(User.id).where(User.email == c.email)))
    ev = sub_event(ws["id"], plan="starter", user_id=uid)
    send_webhook(c, ev)
    assert "cancel it first" in c.get(f"/w/{ws['slug']}/settings").text
    r = c.post("/account/delete", data={"password": "another long password", "confirm": "delete my account"})
    assert "keep renewing" in r.text
    send_webhook(c, sub_event(ws["id"], sid=ev["data"]["id"], plan="starter", user_id=uid, cancel=True))
    r = c.post("/account/delete", data={"password": "another long password", "confirm": "delete my account"},
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_free_viewers(client, hosted, new_client):
    """Viewers join a full workspace without counting toward the plan's editor limit."""
    assert billing.FREE_VIEWERS
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    a, b, v, e = new_client(), new_client(), new_client(), new_client()
    for x in (a, b):
        client.post(f"/w/{ws['slug']}/members/invite", data={"email": x.email, "role": "editor"})
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": v.email, "role": "viewer"}, follow_redirects=False)
    assert "Added" in r.headers["location"].replace("%20", " ")
    page = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "viewer"})
    assert "/invite/" in page.text  # viewer links don't count either
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": e.email, "role": "editor"}, follow_redirects=False)
    assert "includes 3 editors" in r.headers["location"].replace("%20", " ")
    assert v.get(f"/w/{ws['slug']}").status_code == 200
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    # turning the free viewer into an editor would go over the limit, so it's refused
    with SessionLocal() as db:
        vid = db.scalar(select(User.id).where(User.email == v.email))
    r = client.post(f"/w/{ws['slug']}/members/{vid}/role", data={"role": "editor"}, follow_redirects=False)
    assert "includes 3 editors" in r.headers["location"].replace("%20", " ")


# --- prices, yearly plans, launch offer, trial ------------------------------------------------------

@pytest.fixture
def yearly(monkeypatch, hosted):
    s = get_settings()
    for key in ("starter", "team", "business"):
        monkeypatch.setattr(s, f"polar_product_{key}_yearly", PRODUCTS[f"{key}_yearly"])
    return hosted


@pytest.fixture
def launch(monkeypatch, hosted):
    s = get_settings()
    for key in ("starter", "team", "business"):
        monkeypatch.setattr(s, f"polar_launch_discount_{key}", DISCOUNTS[key])
    return hosted


def test_plan_prices():
    p = billing.PLANS
    assert [(p[k].price_usd, p[k].launch_usd, p[k].yearly_usd, p[k].launch_yearly_usd)
            for k in ("starter", "team", "business")] == [(29, 19, 290, 190), (89, 59, 890, 590), (199, 149, 1990, 1490)]
    assert billing.LAUNCH_MONTHS == 12


def test_default_trial_is_14_days(monkeypatch):
    monkeypatch.delenv("HOSTED_TRIAL_DAYS", raising=False)
    from app.config import Settings
    assert Settings().hosted_trial_days == 14


def test_yearly_checkout(client, yearly):
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/billing").text
    for text in ("Choose Team monthly", "Choose Team yearly", "$290 <small>a year", "$890 <small>a year", "$1,990 <small>a year",
                 "costs the same as ten months"):
        assert text in page
    r = client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "business", "interval": "year"},
                    follow_redirects=False)
    assert r.headers["location"] == "https://sandbox.polar.sh/checkout/chk_1"
    payload = yearly[-1][3]
    assert payload["products"] == ["prod-business-y"] and "discount_id" not in payload
    assert payload["allow_trial"] is False
    assert "Pick%20one" in client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team", "interval": "week"},
                                       follow_redirects=False).headers["location"]


def test_yearly_refused_until_set_up(client, hosted):
    ws = new_ws(client)
    r = client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team", "interval": "year"},
                    follow_redirects=False)
    assert "sandbox.polar.sh" not in r.headers["location"]


def test_yearly_subscription_shows_yearly_price(client, yearly):
    ws = new_ws(client)
    ev = sub_event(ws["id"], plan="team_yearly", user_id=main_user_id())
    assert send_webhook(client, ev).status_code == 202
    with SessionLocal() as db:
        sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == ev["data"]["id"]))
        assert (sub.plan, sub.billing_interval, sub.founding) == ("team", "year", False)
    assert "$890 a year" in client.get(f"/w/{ws['slug']}/billing").text


def test_launch_offer_checkout_and_founding_customer(client, launch):
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$59 a month</strong> for 12 months, then $89" in page and "Founding customers" in page
    client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team"}, follow_redirects=False)
    payload = launch[-1][3]
    assert payload["products"] == ["prod-team"]
    assert payload["discount_id"] == "disc-team" and payload["allow_discount_codes"] is False
    ev = sub_event(ws["id"], plan="team", user_id=main_user_id())
    ev["data"]["discount_id"] = "disc-team"
    send_webhook(client, ev)
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$59 a month for the first 12 months, then $89" in page and "Founding customer" in page
    # a later event without the discount (after the 12 months) keeps the founding mark
    ev2 = sub_event(ws["id"], sid=ev["data"]["id"], plan="team", user_id=main_user_id())
    send_webhook(client, ev2)
    with SessionLocal() as db:
        assert db.scalar(select(BillingSubscription.founding)
                         .where(BillingSubscription.polar_subscription_id == ev["data"]["id"])) is True


def test_no_yearly_launch_offer_without_its_discounts(client, launch, monkeypatch):
    s = get_settings()
    for key in ("starter", "team", "business"):
        monkeypatch.setattr(s, f"polar_product_{key}_yearly", PRODUCTS[f"{key}_yearly"])
    ws = new_ws(client)
    assert "for the first year" not in client.get(f"/w/{ws['slug']}/billing").text
    client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team", "interval": "year"}, follow_redirects=False)
    assert "discount_id" not in launch[-1][3]


@pytest.fixture
def yearly_launch(monkeypatch, launch):
    s = get_settings()
    for key in ("starter", "team", "business"):
        monkeypatch.setattr(s, f"polar_product_{key}_yearly", PRODUCTS[f"{key}_yearly"])
        monkeypatch.setattr(s, f"polar_launch_discount_{key}_yearly", DISCOUNTS[f"{key}_yearly"])
    return launch


def test_yearly_launch_offer_checkout_and_founding_customer(client, yearly_launch):
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "<strong>$590</strong> for the first year, then $890 a year" in page
    assert "<strong>$1,490</strong> for the first year, then $1,990 a year" in page
    assert "or their first year on a yearly plan" in page
    client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team", "interval": "year"}, follow_redirects=False)
    payload = yearly_launch[-1][3]
    assert payload["products"] == ["prod-team-y"]
    assert payload["discount_id"] == "disc-team-y" and payload["allow_discount_codes"] is False
    # the monthly checkout still takes the monthly discount
    client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team"}, follow_redirects=False)
    assert yearly_launch[-1][3]["discount_id"] == "disc-team"
    ev = sub_event(ws["id"], plan="team_yearly", user_id=main_user_id())
    ev["data"]["discount_id"] = "disc-team-y"
    send_webhook(client, ev)
    with SessionLocal() as db:
        sub = db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == ev["data"]["id"]))
        assert (sub.plan, sub.billing_interval, sub.founding) == ("team", "year", True)
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$590 for the first year, then $890 a year" in page and "Founding customer" in page


def test_monthly_and_yearly_share_the_launch_limit(client, yearly_launch, monkeypatch):
    with SessionLocal() as db:
        taken = billing.founding_count(db)
    monkeypatch.setattr(get_settings(), "launch_offer_limit", taken + 1)
    ws = new_ws(client)
    ev = sub_event(ws["id"], plan="starter_yearly", user_id=main_user_id())
    ev["data"]["discount_id"] = "disc-starter-y"
    send_webhook(client, ev)
    other = new_ws(client)
    page = client.get(f"/w/{other['slug']}/billing").text
    assert "Founding customers" not in page and "for the first year" not in page
    for interval in ("month", "year"):
        client.post(f"/w/{other['slug']}/billing/checkout", data={"plan": "starter", "interval": interval},
                    follow_redirects=False)
        assert "discount_id" not in yearly_launch[-1][3]


def test_launch_offer_closes_at_the_limit(client, launch, monkeypatch):
    with SessionLocal() as db:
        taken = billing.founding_count(db)
    monkeypatch.setattr(get_settings(), "launch_offer_limit", taken + 1)
    ws = new_ws(client)
    client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "starter"}, follow_redirects=False)
    assert launch[-1][3]["discount_id"] == "disc-starter"
    ev = sub_event(ws["id"], plan="starter", user_id=main_user_id())
    ev["data"]["discount"] = {"id": "disc-starter"}
    send_webhook(client, ev)
    other = new_ws(client)
    page = client.get(f"/w/{other['slug']}/billing").text
    assert "Founding customers" not in page and "$29 <small>a month" in page
    client.post(f"/w/{other['slug']}/billing/checkout", data={"plan": "starter"}, follow_redirects=False)
    assert "discount_id" not in launch[-1][3]


def test_payer_cannot_leave_or_be_removed_while_the_plan_renews(client, hosted, new_client):
    # QC M3: the payer could leave (or be removed, or demoted), and then nobody could manage or cancel the plan.
    from urllib.parse import unquote

    from app.models import WorkspaceMember
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"])
    payer = main_user_id()
    co = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": co.email, "role": "owner"})

    def msg(r):
        assert r.status_code == 303
        return unquote(r.headers["location"])

    def still_owner():
        with SessionLocal() as db:
            m = db.get(WorkspaceMember, (uuid.UUID(ws["id"]), uuid.UUID(payer)))
            return m is not None and m.role == "owner"

    r = client.post(f"/w/{ws['slug']}/members/{payer}/remove", follow_redirects=False)
    assert "You pay for this workspace's Team plan" in msg(r) and "before you leave" in msg(r)
    r = co.post(f"/w/{ws['slug']}/members/{payer}/remove", follow_redirects=False)
    assert f"{MAIN_EMAIL} pays for this workspace's Team plan" in msg(r)
    r = co.post(f"/w/{ws['slug']}/members/{payer}/role", data={"role": "editor"}, follow_redirects=False)
    assert "before they stop being an owner" in msg(r)
    r = client.post(f"/w/{ws['slug']}/members/{payer}/role", data={"role": "viewer"}, follow_redirects=False)
    assert "before you stop being an owner" in msg(r)
    assert still_owner()
    # the other owner isn't the payer: they can leave
    co_id = str(co.get("/api/v1/me").json()["id"])
    r = co.post(f"/w/{ws['slug']}/members/{co_id}/remove", follow_redirects=False)
    assert "You left" in msg(r)
    # once the plan is cancelled (it ends at the period end), the payer may go
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": co.email, "role": "owner"})
    send_webhook(client, sub_event(ws["id"], sid=sid, cancel=True, user_id=payer))
    r = co.post(f"/w/{ws['slug']}/members/{payer}/role", data={"role": "editor"}, follow_redirects=False)
    assert "is now editor" in msg(r)


def test_business_payer_can_leave_one_workspace_they_still_manage_elsewhere(client, hosted, new_client):
    from urllib.parse import unquote
    first, second = new_ws(client), new_ws(client)
    put_on_plan(client, first["id"], plan="business")
    with SessionLocal() as db:
        sub_id = db.get(Workspace, first["id"]).billing_subscription_id
    client.post(f"/w/{second['slug']}/billing/use/{sub_id}")
    co = new_client()
    client.post(f"/w/{second['slug']}/members/invite", data={"email": co.email, "role": "owner"})
    r = client.post(f"/w/{second['slug']}/members/{main_user_id()}/remove", follow_redirects=False)
    assert "You left" in unquote(r.headers["location"])


def test_plan_bar_wording_edge_cases(client, hosted):
    # QC L6: a cancelled plan with no period end said "ends on ."; C2: "covers 1 workspace, and older ones use them".
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], cancel=True)
    with SessionLocal() as db:
        db.get(BillingSubscription, db.get(Workspace, ws["id"]).billing_subscription_id).current_period_end = None
        db.commit()
    page = client.get(f"/w/{ws['slug']}").text
    assert "is cancelled and ends at the end of the period." in page and "ends on ." not in page
    second = new_ws(client)
    send_webhook(client, sub_event(second["id"], sid=sid, user_id=main_user_id()))
    page = client.get(f"/w/{second['slug']}").text
    assert "covers 1 workspace, and an older one uses it." in page


@pytest.mark.parametrize("field,value", [("product", "prod_s"), ("metadata", ["x"]), ("customer", "cus_1"),
                                         ("product_id", ["prod-team"]), ("discount", 5), ("customer_id", 7),
                                         ("status", {"a": 1}), ("id", 12)])
def test_webhook_with_unexpected_field_types_is_not_a_500(client, hosted, field, value):
    # QC L7: a signed event whose fields had other types raised AttributeError (500, so Polar retries forever).
    ev = sub_event(new_ws(client)["id"], user_id=main_user_id())
    if field == "product":
        del ev["data"]["product_id"]
    ev["data"][field] = value
    r = send_webhook(client, ev)
    assert r.status_code in (202, 400), r.text


def test_operator_workspaces_need_no_plan(client, hosted, monkeypatch, new_client):
    # the operator's own workspaces stay writable after the trial, at no charge; nobody else's do
    ws = new_ws(client)
    other = new_client()
    other_ws = new_ws(other)
    monkeypatch.setattr(get_settings(), "operator_emails", MAIN_EMAIL.upper())
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).status_code == 201
    assert other.post(f"/api/v1/workspaces/{other_ws['id']}/projects", json={"name": "p"}).status_code == 402
    with SessionLocal() as db:
        st = billing.state(db, db.get(Workspace, uuid.UUID(ws["id"])))
    assert st.status == "operator" and st.plan.key == "business" and st.allows("evidence_ai")

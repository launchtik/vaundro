"""The account center (master plan step 36): cancel and undo from Billing, payments and invoices, the usage page,
invitation emails, and the account page's list of workspaces and plans.

Polar is never called: ``polar.send`` is a fake. Mail goes to app.mail.outbox.
"""
import itertools
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import account_web, invite_mail, mail
from app.billing import polar
from app.db import SessionLocal
from app.models import AuditEvent, BillingOrder, BillingSubscription, TranscriptionUsage, User, Workspace
from tests.conftest import MAIN_EMAIL
from tests.test_billing import hosted, main_user_id, new_ws, put_on_plan, send_webhook, sub_event  # noqa: F401
from tests.test_email import mail_on  # noqa: F401

_n = itertools.count()


def _sub(sid):
    with SessionLocal() as db:
        return db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == sid))


def _events(ws_id, action):
    with SessionLocal() as db:
        return db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == uuid.UUID(str(ws_id)),
                                                   AuditEvent.action == action)).all()


@pytest.fixture
def polar_fake(monkeypatch, hosted):
    """Answers for the account center's Polar calls; ``answers[(method, path)]`` is a dict or an exception."""
    answers = {}
    calls = []
    before = polar.send

    def fake(method, url, token, payload):
        path = url.split("/v1/", 1)[1] if "/v1/" in url else url
        calls.append((method, "/v1/" + path, payload))
        key = (method, "/v1/" + path)
        if key in answers:
            a = answers[key]
            if isinstance(a, Exception):
                raise a
            return a(payload) if callable(a) else a
        return before(method, url, token, payload)

    monkeypatch.setattr(polar, "send", fake)
    return answers, calls


def _on_plan(client, plan="team"):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan=plan)
    return ws, sid


def _echo(ws_id, sid, plan="team"):
    """What Polar answers to PATCH /v1/subscriptions/{id}: the subscription with the new cancel flag."""
    def answer(payload):
        return sub_event(ws_id, sid=sid, plan=plan, user_id=main_user_id(),
                         cancel=payload["cancel_at_period_end"],
                         modified=datetime.now(timezone.utc) + timedelta(seconds=1))["data"]
    return answer


# --- cancel and undo -------------------------------------------------------------------------------

def test_payer_cancels_at_period_end_and_undoes(client, polar_fake):
    answers, calls = polar_fake
    ws, sid = _on_plan(client)
    answers[("PATCH", f"/v1/subscriptions/{sid}")] = _echo(ws["id"], sid)
    page = client.get(f"/w/{ws['slug']}/billing")
    assert f'href="/w/{ws["slug"]}/billing/cancel"' in page.text
    form = client.get(f"/w/{ws['slug']}/billing/cancel")
    assert form.status_code == 200 and "Cancel the Team plan" in form.text and "nothing is deleted" in form.text.lower()

    r = client.post(f"/w/{ws['slug']}/billing/cancel", data={"reason": "too_expensive", "comment": "  budget cut "},
                    follow_redirects=False)
    assert r.status_code == 303
    assert calls[-1] == ("PATCH", f"/v1/subscriptions/{sid}",
                         {"cancel_at_period_end": True, "customer_cancellation_reason": "too_expensive",
                          "customer_cancellation_comment": "budget cut"})
    assert _sub(sid).cancel_at_period_end and _sub(sid).status == "active"
    page = client.get(r.headers["location"])
    assert "keeps working until" in page.text and "Keep the plan" in page.text
    assert f'href="/w/{ws["slug"]}/billing/cancel"' not in page.text
    assert [e.details.get("reason") for e in _events(ws["id"], "billing.cancelled")] == ["too_expensive"]
    # still writable: a cancelled plan works until the period ends
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "still works"}).status_code == 201

    r = client.post(f"/w/{ws['slug']}/billing/resume", follow_redirects=False)
    assert calls[-1] == ("PATCH", f"/v1/subscriptions/{sid}", {"cancel_at_period_end": False})
    assert not _sub(sid).cancel_at_period_end
    assert "will renew" in client.get(r.headers["location"]).text
    assert len(_events(ws["id"], "billing.cancel_undone")) == 1


def test_cancel_drops_unknown_reason_and_never_revokes(client, polar_fake):
    answers, calls = polar_fake
    ws, sid = _on_plan(client)
    answers[("PATCH", f"/v1/subscriptions/{sid}")] = {"ok": True}  # an answer without the subscription
    client.post(f"/w/{ws['slug']}/billing/cancel", data={"reason": "made_up", "comment": ""})
    assert calls[-1][2] == {"cancel_at_period_end": True}
    assert _sub(sid).cancel_at_period_end
    assert not any(m == "DELETE" or "revoke" in p for m, p, _ in calls)


def test_polar_error_changes_nothing(client, polar_fake):
    answers, _ = polar_fake
    ws, sid = _on_plan(client)
    answers[("PATCH", f"/v1/subscriptions/{sid}")] = polar.PolarError("down", 503)
    r = client.post(f"/w/{ws['slug']}/billing/cancel", data={}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/w/{ws['slug']}/billing/cancel")
    assert "nothing changed" in client.get(r.headers["location"]).text
    assert not _sub(sid).cancel_at_period_end and not _events(ws["id"], "billing.cancelled")


def test_only_the_payer_cancels(client, polar_fake, new_client):
    answers, calls = polar_fake
    ws, sid = _on_plan(client)
    co = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": co.email, "role": "owner"})
    n = len(calls)
    r = co.post(f"/w/{ws['slug']}/billing/cancel", data={}, follow_redirects=False)
    assert "Only the person who pays" in co.get(r.headers["location"]).text
    assert co.get(f"/w/{ws['slug']}/billing/cancel", follow_redirects=False).status_code == 303
    assert len(calls) == n and not _sub(sid).cancel_at_period_end
    ed = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": ed.email, "role": "editor"})
    assert ed.post(f"/w/{ws['slug']}/billing/cancel", data={}).status_code == 403


def test_no_plan_nothing_to_cancel(client, polar_fake):
    ws = new_ws(client)
    r = client.get(f"/w/{ws['slug']}/billing/cancel", follow_redirects=False)
    assert "no plan to cancel" in client.get(r.headers["location"]).text


# --- payments and invoices -------------------------------------------------------------------------

def order_event(sid, *, oid=None, status="paid", amount=8900, reason="subscription_cycle", modified=None,
                etype="order.paid", invoice=False, created=None):
    modified = modified or datetime.now(timezone.utc)
    return {"type": etype, "timestamp": modified.isoformat(), "data": {
        "id": oid or f"ord_{uuid.uuid4().hex[:12]}", "status": status, "billing_reason": reason,
        "total_amount": amount, "refunded_amount": 0, "currency": "usd", "subscription_id": sid,
        "invoice_number": "VAU-0001", "is_invoice_generated": invoice,
        "created_at": (created or modified).isoformat(), "modified_at": modified.isoformat(),
        # fields Vaundro doesn't keep
        "customer": {"email": "payer@example.com", "billing_address": {"line1": "1 Somewhere St"}},
        "items": [{"label": "Team"}]}}


def _order(oid):
    with SessionLocal() as db:
        return db.scalar(select(BillingOrder).where(BillingOrder.polar_order_id == oid))


def test_order_webhooks_keep_minimal_payment_records(client, polar_fake):
    ws, sid = _on_plan(client)
    ev = order_event(sid, status="pending", etype="order.created")
    assert send_webhook(client, ev).status_code == 202
    oid = ev["data"]["id"]
    o = _order(oid)
    assert o.status == "pending" and o.total_amount == 8900 and o.billing_subscription_id == _sub(sid).id
    later = datetime.now(timezone.utc) + timedelta(minutes=1)
    send_webhook(client, order_event(sid, oid=oid, status="paid", modified=later, created=ev["data"]["created_at"] and
                                     datetime.fromisoformat(ev["data"]["created_at"])))
    send_webhook(client, order_event(sid, oid=oid, status="pending", modified=later - timedelta(minutes=5)))  # stale
    o = _order(oid)
    assert o.status == "paid"
    cols = {c.name for c in BillingOrder.__table__.columns}
    assert not {"email", "customer_email", "billing_address", "items"} & cols
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "$89.00" in page and "Renewal" in page and f"/billing/invoice/{o.id}" in page


def test_order_before_its_subscription_is_linked_later(client, polar_fake):
    ws = new_ws(client)
    sid = f"sub_{uuid.uuid4().hex[:12]}"
    ev = order_event(sid, reason="subscription_create")
    send_webhook(client, ev)
    assert _order(ev["data"]["id"]).billing_subscription_id is None
    put_on_plan(client, ws["id"], sid=sid)
    assert _order(ev["data"]["id"]).billing_subscription_id == _sub(sid).id


def test_invoice_link_and_not_ready_messages(client, polar_fake, new_client):
    answers, calls = polar_fake
    ws, sid = _on_plan(client)
    ev = order_event(sid)
    send_webhook(client, ev)
    o = _order(ev["data"]["id"])
    url = f"/w/{ws['slug']}/billing/invoice/{o.id}"
    pid = ev["data"]["id"]

    answers[("GET", f"/v1/orders/{pid}/invoice")] = polar.PolarError("not found", 404)
    answers[("POST", f"/v1/orders/{pid}/invoice")] = polar.PolarError("missing details", 422)
    r = client.get(url, follow_redirects=False)
    assert "billing name and address" in client.get(r.headers["location"]).text

    answers[("POST", f"/v1/orders/{pid}/invoice")] = {}
    r = client.get(url, follow_redirects=False)
    assert "making the invoice" in client.get(r.headers["location"]).text
    assert calls[-1][:2] == ("POST", f"/v1/orders/{pid}/invoice")

    answers[("GET", f"/v1/orders/{pid}/invoice")] = {"url": "https://polar-invoices.example/inv.pdf"}
    r = client.get(url, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "https://polar-invoices.example/inv.pdf"
    assert _order(pid).invoice_ready

    # a co-owner who doesn't pay sees no payments and can't open the invoice
    co = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": co.email, "role": "owner"})
    assert "$89.00" not in co.get(f"/w/{ws['slug']}/billing").text
    assert co.get(url).status_code == 404


def test_unpaid_order_has_no_invoice(client, polar_fake):
    answers, calls = polar_fake
    ws, sid = _on_plan(client)
    ev = order_event(sid, status="pending", etype="order.created")
    send_webhook(client, ev)
    n = len(calls)
    r = client.get(f"/w/{ws['slug']}/billing/invoice/{_order(ev['data']['id']).id}", follow_redirects=False)
    assert "gone through, so it has no invoice" in client.get(r.headers["location"]).text and len(calls) == n


# --- usage page ------------------------------------------------------------------------------------

def test_usage_page_self_hosted(client, new_client):
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/usage")
    assert page.status_code == 200 and "This server sets no plan limits" in page.text and "No monthly limit" in page.text
    assert "What this workspace holds" in page.text and f'href="/w/{ws["slug"]}/usage"' in page.text  # sidebar
    v = new_client()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": v.email, "role": "viewer"})
    vp = v.get(f"/w/{ws['slug']}/usage")
    assert vp.status_code == 200 and "What this workspace holds" not in vp.text and "Open invites" not in vp.text
    assert new_client().get(f"/w/{ws['slug']}/usage").status_code == 404


def test_usage_page_on_a_plan(client, polar_fake):
    ws, sid = _on_plan(client, plan="team")
    with SessionLocal() as db:
        db.add(TranscriptionUsage(workspace_id=uuid.UUID(ws["id"]), billing_subscription_id=_sub(sid).id,
                                  seconds=3 * 3600))
        db.commit()
    page = client.get(f"/w/{ws['slug']}/usage").text
    assert "3 of 40 hours used this month" in page and "120 requests a minute" in page
    assert f'href="/w/{ws["slug"]}/billing"' in page


def test_hours_by_month_counts_only_this_workspace():
    with SessionLocal() as db:
        a = Workspace(name="u-a", slug=f"u-a-{next(_n)}")
        b = Workspace(name="u-b", slug=f"u-b-{next(_n)}")
        db.add_all([a, b])
        db.flush()
        now = datetime(2027, 3, 15, tzinfo=timezone.utc)
        db.add_all([TranscriptionUsage(workspace_id=a.id, seconds=1800, recorded_at=datetime(2027, 3, 2, tzinfo=timezone.utc)),
                    TranscriptionUsage(workspace_id=a.id, seconds=3600, recorded_at=datetime(2027, 1, 31, 23, tzinfo=timezone.utc)),
                    TranscriptionUsage(workspace_id=a.id, seconds=99, recorded_at=datetime(2026, 9, 1, tzinfo=timezone.utc)),
                    TranscriptionUsage(workspace_id=b.id, seconds=7200, recorded_at=datetime(2027, 3, 3, tzinfo=timezone.utc))])
        db.flush()
        rows = account_web.hours_by_month(db, a.id, now=now)
        db.rollback()
    assert [(d.month, s) for d, s in rows] == [(10, 0), (11, 0), (12, 0), (1, 3600), (2, 0), (3, 1800)]


# --- invitation emails -----------------------------------------------------------------------------

def test_invite_email_goes_when_ticked(client, mail_on):
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/members").text
    assert 'name="notify"' in page and "does not email invites" not in page
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "New.Person@Example.com", "role": "editor",
                                                              "notify": "1"}, follow_redirects=False)
    page = client.get(r.headers["location"]).text
    assert "Emailed the invite to new.person@example.com" in page and "/invite/" in page
    (m,) = [m for m in mail_on if m.to == "new.person@example.com"]
    assert ws["name"] in m.subject and "an editor" in m.body and "http://testserver/invite/" in m.body
    token = m.body.split("/invite/")[1].split()[0]
    assert token in page  # the same link the owner sees
    assert len(_events(ws["id"], "invite.emailed")) == 1


def test_invite_not_emailed_unless_ticked_or_without_address(client, mail_on):
    ws = new_ws(client)
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": "quiet@example.com", "role": "viewer"})
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "viewer", "notify": "1"})
    assert mail_on == []


def test_existing_account_gets_an_added_note(client, mail_on, new_client):
    ws = new_ws(client)
    other = new_client()
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": other.email, "role": "viewer", "notify": "1"},
                    follow_redirects=False)
    assert "get an email" in client.get(r.headers["location"]).text
    (m,) = [m for m in mail_on if m.to == other.email]
    assert "a viewer" in m.body and f"http://testserver/w/{ws['slug']}" in m.body and "/invite/" not in m.body


def test_invite_emails_have_a_daily_limit(client, mail_on, monkeypatch):
    monkeypatch.setattr(invite_mail, "DAILY_LIMIT", 2)
    ws = new_ws(client)
    for i in range(3):
        r = client.post(f"/w/{ws['slug']}/members/invite",
                        data={"email": f"lim{i}-{next(_n)}@example.com", "role": "viewer", "notify": "1"},
                        follow_redirects=False)
    assert len(mail_on) == 2
    page = client.get(r.headers["location"]).text
    assert "but didn" in page and "/invite/" in page  # the third invite still exists


def test_no_email_checkbox_when_mail_is_off(client):
    ws = new_ws(client)
    assert not mail.enabled()
    page = client.get(f"/w/{ws['slug']}/members").text
    assert 'name="notify"' not in page and "send email." in page
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": "x@example.com", "role": "viewer", "notify": "1"})
    assert not _events(ws["id"], "invite.emailed")


# --- account page ----------------------------------------------------------------------------------

def test_account_page_lists_workspaces_with_plans(client, polar_fake):
    ws, sid = _on_plan(client, plan="starter")
    page = client.get("/account").text
    assert 'id="workspaces"' in page and "Workspaces and plans" in page
    assert "Starter, renews" in page
    for href in ("billing", "usage", "members", "settings#export", "settings#delete"):
        assert f'href="/w/{ws["slug"]}/{href}"' in page
    bare = new_ws(client)
    assert "Read-only: no plan covers it" in client.get("/account").text
    assert bare["slug"] in client.get("/account").text


def test_account_page_self_hosted_has_no_plan_words(client):
    ws = new_ws(client)
    page = client.get("/account").text
    assert f'href="/w/{ws["slug"]}/usage"' in page and "renews" not in page and f'/w/{ws["slug"]}/billing' not in page


def test_plan_label_for_each_status():
    from app import billing
    plan = billing.PLANS["team"]
    end = datetime(2027, 2, 3, tzinfo=timezone.utc)
    sub = BillingSubscription(current_period_end=end)
    assert account_web.plan_label(billing.PlanState.unlimited()) is None
    assert account_web.plan_label(billing.PlanState("active", True, plan, sub)) == "Team, renews 3 February 2027"
    assert account_web.plan_label(billing.PlanState("ending", True, plan, sub)) == "Team, cancelled, ends 3 February 2027"
    assert account_web.plan_label(billing.PlanState("past_due", True, plan, sub)) == "Team, payment failed"
    assert account_web.plan_label(billing.PlanState("over_members", False, plan, sub)) == "Read-only: too many editors"
    assert account_web.plan_label(billing.PlanState("lapsed", False, None, sub)) == "Read-only: no plan covers it"

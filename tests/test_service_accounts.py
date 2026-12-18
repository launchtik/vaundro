"""Service accounts (app/service_accounts.py, app/service_accounts_web.py) and audit streaming (app/audit_stream.py),
master plan step 80."""
import re
import uuid

import pytest
from sqlalchemy import select

from app import auth, service_accounts, webhooks
from app.db import SessionLocal
from app.models import ApiToken, User, WebhookDelivery
from tests.helpers import make_project, signed_in_client
from tests.test_auth import add_member, anon
from tests.test_billing import hosted, new_ws  # noqa: F401
from tests.test_webhooks import _add, _deliveries, _ep, _run, net, sent  # noqa: F401


def _make(client, ws, name="CI bot", role="editor"):
    r = client.post(f"/w/{ws['slug']}/service-accounts", data={"name": name, "role": role}, follow_redirects=False)
    assert r.status_code == 303, r.text
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.service_workspace_id == uuid.UUID(ws["id"]), User.name == name))
        db.expunge(u)
        return u


def _token(client, ws, account, scope="write"):
    r = client.post(f"/w/{ws['slug']}/service-accounts/{account.id}/tokens", data={"name": "deploy", "scope": scope})
    assert r.status_code == 200, r.text
    return re.search(r"vd_[A-Za-z0-9_\-]+", r.text).group(0)


def test_service_account_gets_a_token_that_works_and_revokes_at_once(client):
    ws, proj = make_project(client, "Robots")
    bot = _make(client, ws)
    secret = _token(client, ws, bot)
    page = client.get(f"/w/{ws['slug']}/service-accounts").text
    assert secret not in page  # the secret shows once
    api = anon(client.app)
    h = {"authorization": f"Bearer {secret}"}
    assert api.get("/api/v1/workspaces", headers=h).status_code == 200
    with SessionLocal() as db:
        tok = db.scalar(select(ApiToken).where(ApiToken.user_id == bot.id))
    r = client.post(f"/w/{ws['slug']}/service-accounts/{bot.id}/tokens/{tok.id}/revoke", follow_redirects=False)
    assert r.status_code == 303
    assert api.get("/api/v1/workspaces", headers=h).status_code == 401


def test_service_account_cannot_sign_in_or_hold_a_session(client):
    ws, _ = make_project(client, "No login")
    bot = _make(client, ws)
    r = anon(client.app).post("/login", data={"email": bot.email, "password": "anything at all"})
    assert r.status_code == 400
    with SessionLocal() as db:
        u = db.get(User, bot.id)
        assert u.password_hash is None and u.is_service
        with pytest.raises(ValueError):
            auth.start_session(db, u)


def test_service_account_stays_in_its_workspace_and_is_never_owner(client):
    ws, _ = make_project(client, "Home")
    other, _ = make_project(client, "Elsewhere")
    bot = _make(client, ws, role="viewer")
    with SessionLocal() as db:
        u = db.get(User, bot.id)
        with pytest.raises(ValueError):
            auth.add_member(db, uuid.UUID(other["id"]), u.id, "viewer")
        with pytest.raises(ValueError):
            service_accounts.create(db, db.get(service_accounts.Workspace, uuid.UUID(ws["id"])), "Boss", "owner")
    r = client.post(f"/w/{other['slug']}/members/invite", data={"email": bot.email, "role": "viewer"})
    assert "service account" in r.text


def test_members_page_lists_service_accounts_apart(client):
    ws, _ = make_project(client, "Listing")
    bot = _make(client, ws, name="Nightly export")
    page = client.get(f"/w/{ws['slug']}/members").text
    assert "Service accounts" in page and "Nightly export" in page
    assert bot.email not in page.split("Service accounts")[0]


def test_role_change_and_remove(client):
    ws, _ = make_project(client, "Roles")
    bot = _make(client, ws)
    base = f"/w/{ws['slug']}/service-accounts/{bot.id}"
    assert client.post(f"{base}/role", data={"role": "viewer"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert auth.role_in(db, db.get(User, bot.id), uuid.UUID(ws["id"])) == "viewer"
    assert client.post(f"{base}/delete", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(User, bot.id) is None


def test_only_owners_reach_the_page(app, client):
    ws, _ = make_project(client, "Owners only")
    bot = _make(client, ws)
    editor = signed_in_client(app)
    add_member(client, ws, editor.email, "editor")
    stranger = signed_in_client(app)
    url = f"/w/{ws['slug']}/service-accounts"
    assert editor.get(url).status_code == 403
    assert editor.post(f"{url}/{bot.id}/tokens", data={"name": "x", "scope": "read"}).status_code == 403
    assert stranger.get(url).status_code == 404
    other, _ = make_project(client, "Not yours")
    assert client.post(f"/w/{other['slug']}/service-accounts/{bot.id}/delete").status_code == 404


def test_plan_without_service_accounts_refuses(client, hosted):
    ws = new_ws(client)
    r = client.post(f"/w/{ws['slug']}/service-accounts", data={"name": "Bot", "role": "viewer"})
    assert r.status_code in (402, 403) or "plan" in r.text.lower()
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.service_workspace_id == uuid.UUID(ws["id"]))) is None


# --- audit streaming ------------------------------------------------------------------------------------------------

def test_audit_entries_stream_signed_and_retry(client, net, sent):
    ws, _ = make_project(client, "Stream")
    _add(client, ws["slug"], events=["audit.event"])
    ep = _ep(ws["id"])
    _make(client, ws, name="Streamed bot")
    rows = _deliveries(ep.id, "audit.event")
    assert any(d.payload["data"]["entry"]["action"] == "service_account.created" for d in rows)
    sent["answer"] = (500, "server error")
    _run()
    failed = [d for d in _deliveries(ep.id, "audit.event") if d.status == "pending" and d.attempts >= 1]
    assert failed and failed[0].next_attempt_at is not None
    call = sent["calls"][0]
    assert call["secret"] == webhooks.decrypt(ep.secret_enc) and call["payload"]["type"] == "audit.event"


def test_other_events_do_not_stream_audit_entries(client, net, sent):
    ws, _ = make_project(client, "No stream")
    _add(client, ws["slug"], events=["interview.added"])
    ep = _ep(ws["id"])
    _make(client, ws, name="Quiet bot")
    assert _deliveries(ep.id, "audit.event") == []


def test_audit_stream_refuses_private_addresses(client, net):
    ws, _ = make_project(client, "Stream private")
    r = _add(client, ws["slug"], url="https://inside.internal.test/audit", events=["audit.event"])
    assert "private or internal" in r.text


def test_audit_streaming_needs_its_plan(client, hosted, net):
    ws = new_ws(client)
    r = _add(client, ws["slug"], events=["audit.event"])
    assert r.status_code in (200, 402, 403)
    with SessionLocal() as db:
        from app.models import WebhookEndpoint
        assert db.scalar(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == uuid.UUID(ws["id"]))) is None


# --- /org/tokens ----------------------------------------------------------------------------------------------------

def test_org_tokens_lists_and_revokes_across_workspaces(client, hosted, new_client):
    from tests.test_org import _audit, _business, _email
    sub_id, wss = _business(client)
    person = new_client()
    client.post(f"/w/{wss[1]['slug']}/members/invite", data={"email": _email(person), "role": "editor"})
    r = person.post("/account/tokens", data={"name": "laptop script", "scope": "read"})
    assert r.status_code in (200, 303), r.text
    bot = _make(client, wss[0], name="Org bot")
    _token(client, wss[0], bot)
    page = client.get("/org/tokens")
    assert page.status_code == 200 and "laptop script" in page.text and "Org bot" in page.text
    assert person.get("/org/tokens").status_code == 404
    with SessionLocal() as db:
        tok = db.scalar(select(ApiToken).where(ApiToken.name == "laptop script",
                                               ApiToken.user_id == select(User.id).where(User.email == _email(person))
                                               .scalar_subquery()))
    r = client.post(f"/org/{sub_id}/tokens/{tok.id}/revoke", follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(ApiToken, tok.id) is None
    assert any(e.details.get("via") == "organization admin"
               for e in _audit(uuid.UUID(wss[1]["id"]), "token.revoked"))
    # a token outside the plan's workspaces can't be reached from here
    stranger = new_client()
    stranger.post("/account/tokens", data={"name": "elsewhere", "scope": "read"})
    with SessionLocal() as db:
        other = db.scalar(select(ApiToken).where(ApiToken.name == "elsewhere"))
    assert client.post(f"/org/{sub_id}/tokens/{other.id}/revoke").status_code == 404

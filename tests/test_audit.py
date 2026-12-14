"""Audit log: sign-ins and owner/admin actions are recorded, owners can read them, and the
table is append-only (no updates, no deletes for a year, no truncate)."""
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import auth
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent
from tests.conftest import MAIN_EMAIL
from tests.helpers import make_project, signed_in_client
from tests.test_auth import anon

KEY = "sk-ant-audit-test-key-WXYZ9876"


def actions(client, ws):
    r = client.get(f"/api/v1/workspaces/{ws['id']}/audit")
    assert r.status_code == 200, r.text
    return r.json()


def find(events, action, target=None):
    return [e for e in events if e["action"] == action and (target is None or e["target"] == target)]


def test_owner_actions_are_recorded(app, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("audit-secret"))
    ws, proj = make_project(client, "Audit study")
    member = signed_in_client(app)

    # invite by link, then revoke it; add an existing account; change its role; remove it
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "viewer"})
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": member.email, "role": "viewer"},
                follow_redirects=False)
    uid = member.get("/api/v1/me").json()["id"]
    client.post(f"/w/{ws['slug']}/members/{uid}/role", data={"role": "editor"}, follow_redirects=False)
    # AI key saved and removed (web), settings saved without a key (API)
    client.post(f"/w/{ws['slug']}/ai-settings", data={"api_key": KEY, "model": ""}, follow_redirects=False)
    client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings", json={"provider": "anthropic", "model": "claude-opus-5-5"})
    client.post(f"/w/{ws['slug']}/ai-settings", data={"remove": "1"}, follow_redirects=False)
    # deletions
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "To delete", "body": "Hello there"}).json()
    h = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 5}).json()
    client.delete(f"/api/v1/projects/{proj['id']}/highlights/{h['id']}")
    client.delete(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}")
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Doomed"}).json()
    client.delete(f"/api/v1/workspaces/{ws['id']}/tags/{tag['id']}")
    client.post(f"/w/{ws['slug']}/members/{uid}/remove", follow_redirects=False)
    client.delete(f"/api/v1/projects/{proj['id']}")

    ev = actions(client, ws)
    links = find(ev, "invite.created", "anyone with the link")
    assert links and links[0]["details"]["role"] == "viewer" and links[0]["actor_email"] == MAIN_EMAIL
    assert find(ev, "member.added", member.email)
    role = find(ev, "member.role_changed", member.email)[0]
    assert role["details"] == {"old_role": "viewer", "new_role": "editor"}
    assert find(ev, "ai_key.saved") and find(ev, "ai_key.removed")
    api_save = find(ev, "ai_settings.saved")[0]
    assert api_save["details"]["model"] == "claude-opus-5-5" and api_save["details"]["via"] == "API"
    assert find(ev, "highlight.deleted", "Hello")
    assert find(ev, "transcript.deleted", "To delete")
    assert find(ev, "tag.deleted", "Doomed")
    assert find(ev, "member.removed", member.email)
    gone = find(ev, "project.deleted", "Audit study")
    assert gone and gone[0]["actor_email"] == MAIN_EMAIL and gone[0]["ip"]
    assert find(ev, "workspace.created")
    # newest first, and no secret ever lands in the log
    assert [e["id"] for e in ev] == sorted((e["id"] for e in ev), reverse=True)
    assert KEY not in str(ev)
    # nor its last four digits, in any field a key could be written to (ids and times are left out: a
    # random id or a timestamp's microseconds can contain "9876" by chance, which once failed CI)
    written = [{k: e.get(k) for k in ("action", "actor_email", "target", "details")} for e in ev]
    assert "9876" not in str(written)

    # the revoke goes in the log too
    page = client.get(f"/w/{ws['slug']}/members").text
    import re
    inv_id = re.search(r"/invites/([0-9a-f-]{36})/revoke", page).group(1)
    client.post(f"/w/{ws['slug']}/invites/{inv_id}/revoke", follow_redirects=False)
    assert find(actions(client, ws), "invite.revoked")
    member.close()


def test_sign_ins_show_for_members_only(app, client):
    ws, _ = make_project(client)
    password = "member password 123"
    member = signed_in_client(app, password=password)
    outsider = signed_in_client(app, password=password)
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": member.email, "role": "editor"},
                follow_redirects=False)

    c = anon(app)
    assert c.post("/login", data={"email": member.email, "password": "wrong password!"}).status_code == 400
    assert c.post("/login", data={"email": member.email, "password": password},
                  follow_redirects=False).status_code == 303
    c.post("/logout")
    c.post("/login", data={"email": outsider.email, "password": "wrong password!"})

    ev = actions(client, ws)
    failed = find(ev, "login.failed", member.email)
    assert failed and failed[0]["details"]["reason"] == "wrong password" and failed[0]["ip"] == "testclient"
    assert find(ev, "login.success", member.email)
    assert not [e for e in ev if e["target"] == outsider.email]  # not a member: not shown here

    # an unknown email is still recorded, account-wide
    c.post("/login", data={"email": "nobody-here@example.com", "password": "wrong password!"})
    with SessionLocal() as db:
        row = db.scalar(select(AuditEvent).where(AuditEvent.target == "nobody-here@example.com"))
        assert row.action == "login.failed" and row.details["reason"] == "no such account" and row.actor_id is None
    auth.throttle.reset("ip:testclient", f"e:{member.email}", f"e:{outsider.email}", "e:nobody-here@example.com")
    member.close()
    outsider.close()


def test_blocked_sign_in_is_recorded(app, client):
    ws, _ = make_project(client)
    password = "blocked password 123"
    member = signed_in_client(app, password=password)
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": member.email, "role": "viewer"},
                follow_redirects=False)
    c = anon(app)
    try:
        for _ in range(auth.throttle.limit):
            c.post("/login", data={"email": member.email, "password": "wrong password!"})
        r = c.post("/login", data={"email": member.email, "password": password})
        assert r.status_code == 429 and "Too many failed attempts" in r.text  # even the right password waits
        assert find(actions(client, ws), "login.blocked", member.email)
    finally:
        auth.throttle.reset("ip:testclient", f"e:{member.email}")
    member.close()


def test_only_owners_can_read_the_log(app, client):
    ws, _ = make_project(client)
    editor = signed_in_client(app)
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": editor.email, "role": "editor"},
                follow_redirects=False)
    assert editor.get(f"/api/v1/workspaces/{ws['id']}/audit").status_code == 403
    assert editor.get(f"/w/{ws['slug']}/audit").status_code in (403, 404)
    assert "Activity log" not in editor.get(f"/w/{ws['slug']}/members").text
    page = client.get(f"/w/{ws['slug']}/audit")
    assert page.status_code == 200 and "Activity log" in page.text and "Member added" in page.text
    assert "Activity log" in client.get(f"/w/{ws['slug']}/members").text
    editor.close()


def test_account_events(app, client):
    password = "account password 123"
    c = signed_in_client(app, password=password)
    c.post("/account/tokens", data={"name": "Laptop", "scope": "read"})
    c.post("/account/password", data={"current": password, "new": "a brand new password"}, follow_redirects=False)
    c.post("/account/sessions/end", follow_redirects=False)
    with SessionLocal() as db:
        rows = db.scalars(select(AuditEvent).where(AuditEvent.actor_email == c.email).order_by(AuditEvent.id)).all()
        got = [r.action for r in rows]
    assert got[0] == "login.success"
    assert {"token.created", "account.password_changed", "account.sessions_ended"} <= set(got)
    tok = next(r for r in rows if r.action == "token.created")
    assert tok.target == "Laptop" and tok.details["scope"] == "read" and "vd_" in tok.details["prefix"]
    c.close()


def test_log_is_append_only(client):
    with SessionLocal() as db:
        ev = AuditEvent(action="test.event", target="append-only check")
        db.add(ev)
        db.commit()
        ev_id = ev.id
    for stmt in ("UPDATE audit_events SET target = 'changed' WHERE id = :id",
                 "DELETE FROM audit_events WHERE id = :id"):
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(stmt), {"id": ev_id})
    with SessionLocal() as db, pytest.raises(DBAPIError):
        db.execute(text("TRUNCATE audit_events"))
    # rows older than a year may be cleaned up
    with SessionLocal() as db:
        db.execute(text("INSERT INTO audit_events (created_at, action) VALUES (now() - interval '400 days', 'test.old')"))
        db.execute(text("DELETE FROM audit_events WHERE action = 'test.old'"))
        db.commit()
        assert db.get(AuditEvent, ev_id).target == "append-only check"


def test_cli_commands_are_recorded(client, capsys):
    from app import cli
    ws, _ = make_project(client)
    email = f"cli-{uuid.uuid4().hex[:6]}@example.com"
    signed_in_client(client.app, email=email).close()
    cli.main(["add-member", ws["slug"], email, "--role", "viewer"])
    cli.main(["create-token", email, "--name", "Script"])
    cli.main(["audit", "--workspace", ws["slug"], "--limit", "5"])
    out = capsys.readouterr().out
    assert "member.added" in out and "command line" in out and email in out
    ev = find(actions(client, ws), "member.added", email)[0]
    assert ev["actor_email"] == "command line" and ev["details"]["via"] == "command line"


def test_cli_add_member_records_what_happened(client, capsys):
    # QC a1 C10: a lower role left the role unchanged but logged "member.added role=viewer"; re-adding logged again.
    from app import cli
    ws, _ = make_project(client)
    email = f"cli-{uuid.uuid4().hex[:6]}@example.com"
    signed_in_client(client.app, email=email).close()
    cli.main(["add-member", ws["slug"], email, "--role", "editor"])
    assert "Added" in capsys.readouterr().out
    cli.main(["add-member", ws["slug"], email, "--role", "viewer"])
    out = capsys.readouterr().out
    assert "already in" in out and "as editor" in out and "never lowers" in out
    cli.main(["add-member", ws["slug"], email, "--role", "editor"])
    assert "Nothing changed" in capsys.readouterr().out
    cli.main(["add-member", ws["slug"], email, "--role", "owner"])
    assert "is now owner" in capsys.readouterr().out
    added = find(actions(client, ws), "member.added", email)
    assert len(added) == 1 and added[0]["details"]["role"] == "editor"
    changed = find(actions(client, ws), "member.role_changed", email)
    assert len(changed) == 1 and changed[0]["details"]["old_role"] == "editor" and changed[0]["details"]["new_role"] == "owner"

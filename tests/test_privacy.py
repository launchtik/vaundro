"""Privacy features the legal drafts promise: idle sign-out, transcript access log, workspace
export, self-service workspace and account deletion, log pruning, and HTTPS behaviour."""
import asyncio
import csv
import io
import json
import zipfile
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app import auth
from app.config import get_settings
from app.db import SessionLocal
from app.mcp_server import mcp
from app.models import AuditEvent, Highlight, Tag, Transcript, TranscriptView, User, UserSession, Workspace
from tests.conftest import MAIN_EMAIL, ORIGIN
from tests.helpers import api_token, make_project, signed_in_client

KEY = "sk-ant-api03-privacy-test-key-1234"


def add_member(owner, ws, email, role):
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": email, "role": role}, follow_redirects=False)
    assert r.status_code == 303, r.text


def session_of(email):
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        return db.scalars(select(UserSession.token_hash).where(UserSession.user_id == uid)).all()


def shift_session(email, *, idle=None, expires_in=None):
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        for s in db.scalars(select(UserSession).where(UserSession.user_id == uid)):
            if idle is not None:
                s.last_seen_at = auth.now() - idle
            if expires_in is not None:
                s.expires_at = auth.now() + expires_in
        db.commit()


def audit_rows(action, workspace_id=None, target=None):
    with SessionLocal() as db:
        q = select(AuditEvent).where(AuditEvent.action == action)
        if workspace_id is not None:
            q = q.where(AuditEvent.workspace_id == workspace_id)
        if target is not None:
            q = q.where(AuditEvent.target == target)
        return db.scalars(q).all()


# --- idle sign-out --------------------------------------------------------------------------------------------

def test_idle_session_is_signed_out(app, client):
    c = signed_in_client(app)
    assert c.get("/account").status_code == 200
    shift_session(c.email, idle=timedelta(minutes=get_settings().session_idle_minutes + 5))
    r = c.get("/account", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=/account&msg=")
    assert "vaundro_session=" in r.headers.get("set-cookie", "")  # cookie cleared
    assert session_of(c.email) == []
    page = c.get(r.headers["location"])
    assert "idle too long" in page.text
    assert c.get("/api/v1/me").status_code == 401


def test_active_session_stays_and_lifetime_does_not_slide(app, client):
    c = signed_in_client(app)
    shift_session(c.email, idle=timedelta(minutes=45))  # under the 2-hour default: still signed in, and touched
    assert c.get("/api/v1/me").status_code == 200
    with SessionLocal() as db:
        s = db.scalar(select(UserSession).where(UserSession.token_hash.in_(session_of(c.email))))
        assert auth.now() - s.last_seen_at < timedelta(minutes=1)
        assert s.expires_at < auth.now() + timedelta(days=get_settings().session_days, minutes=1)
    shift_session(c.email, expires_in=timedelta(seconds=-1))  # past the 30-day lifetime, though active
    assert c.get("/api/v1/me").status_code == 401


def test_form_sent_after_idle_comes_back_to_its_page(app, client):
    c = signed_in_client(app)
    ws = c.post("/workspaces", data={"name": "Idle form"}, follow_redirects=False).headers["location"]
    shift_session(c.email, idle=timedelta(minutes=get_settings().session_idle_minutes + 5))
    r = c.post(f"{ws}/tags", data={"name": "lost"}, headers={"referer": f"http://testserver{ws}?x=1"},
               follow_redirects=False)
    loc = r.headers["location"]
    assert r.status_code == 303 and loc.startswith(f"/login?next={ws}%3Fx%3D1&msg=")
    assert "not%20saved" in loc


def test_form_after_idle_ignores_odd_referer(app, client):
    c = signed_in_client(app)
    shift_session(c.email, idle=timedelta(minutes=get_settings().session_idle_minutes + 5))
    r = c.post("/workspaces", data={"name": "x"}, headers={"referer": "http://testserver//evil.example/"},
               follow_redirects=False)
    assert r.headers["location"].startswith("/login?msg=")


def test_account_page_counts_only_live_sessions(app, client):
    c = signed_in_client(app)
    other = TestClient(app, headers=ORIGIN)  # same account, a second device
    assert other.post("/login", data={"email": c.email, "password": "another long password"},
                      follow_redirects=False).status_code == 303
    assert "Logged in on 2 devices" in c.get("/account").text
    with SessionLocal() as db:  # the second device went idle long ago and never came back
        s = db.get(UserSession, auth.sha256(other.cookies["vaundro_session"]))
        s.last_seen_at = auth.now() - timedelta(minutes=get_settings().session_idle_minutes + 5)
        db.commit()
    assert "Logged in on 1 device." in c.get("/account").text
    other.close()


def test_idle_sign_out_can_be_turned_off(app, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "session_idle_minutes", 0)
    c = signed_in_client(app)
    shift_session(c.email, idle=timedelta(days=3))
    assert c.get("/api/v1/me").status_code == 200


# --- transcript access log --------------------------------------------------------------------------------

def mcp_call(name, **args):
    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool(name, args)).data
    return asyncio.run(go())


def test_transcript_views_are_logged_and_owner_only(app, client, new_client, monkeypatch):
    ws, proj = make_project(client, "Access study")
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "Call with Mina", "body": "Mina: invoices take me hours"}).json()
    viewer, outsider = new_client(), new_client()
    add_member(client, ws, viewer.email, "viewer")

    assert viewer.get(f"/p/{proj['id']}/t/{t['id']}").status_code == 200           # web
    token = api_token(viewer.email)
    assert TestClient(app).get(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}",
                               headers={"authorization": f"Bearer {token}"}).status_code == 200  # API token
    monkeypatch.setenv("VAUNDRO_TOKEN", api_token(MAIN_EMAIL))
    assert mcp_call("get_transcript", transcript_id=t["id"])["title"] == "Call with Mina"  # MCP
    # lists and search are not counted
    client.get(f"/api/v1/projects/{proj['id']}/transcripts")
    client.get(f"/api/v1/projects/{proj['id']}/search", params={"q": "invoices"})

    log = client.get(f"/api/v1/workspaces/{ws['id']}/access-log").json()
    assert [(v["actor_email"], v["via"]) for v in log] == [
        (MAIN_EMAIL, "MCP"), (viewer.email, "API token"), (viewer.email, "web")]
    assert all(v["transcript_title"] == "Call with Mina" and v["transcript_id"] == t["id"] for v in log)
    assert log[2]["ip"]

    page = client.get(f"/w/{ws['slug']}/access")
    assert page.status_code == 200 and "Call with Mina" in page.text and viewer.email in page.text
    assert client.get(f"/w/{ws['slug']}/access?transcript={t['id']}").status_code == 200
    assert "Who opened this" in client.get(f"/p/{proj['id']}/t/{t['id']}").text
    assert "Who opened this" not in viewer.get(f"/p/{proj['id']}/t/{t['id']}").text

    assert viewer.get(f"/w/{ws['slug']}/access").status_code == 403
    assert viewer.get(f"/api/v1/workspaces/{ws['id']}/access-log").status_code == 403
    assert outsider.get(f"/w/{ws['slug']}/access").status_code == 404
    assert outsider.get(f"/api/v1/workspaces/{ws['id']}/access-log").status_code == 404

    # entries outlive the transcript and cannot be changed or deleted
    client.delete(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}")
    assert len(client.get(f"/api/v1/workspaces/{ws['id']}/access-log").json()) == 5  # + the owner and viewer pages above
    with SessionLocal() as db:
        for stmt in ("UPDATE transcript_views SET actor_email = 'x'", "DELETE FROM transcript_views",
                     "TRUNCATE transcript_views"):
            with pytest.raises(DBAPIError):
                db.execute(text(stmt))
            db.rollback()


# --- export ------------------------------------------------------------------------------------------------

def test_workspace_export(app, client, new_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("export-secret"))
    ws, proj = make_project(client, "Export study")
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "Call with Joon", "participant": "Joon",
                          "body": "Joon: the export button is hidden"}).json()
    h = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 6, "end_offset": 33,
                          "note": "=HYPERLINK(\"http://evil\")"}).json()
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "export pain"}).json()
    client.put(f"/api/v1/projects/{proj['id']}/highlights/{h['id']}/tags/{tag['id']}")
    client.post(f"/w/{ws['slug']}/ai-settings", data={"api_key": KEY, "model": ""}, follow_redirects=False)
    editor = new_client()
    add_member(client, ws, editor.email, "editor")

    r = client.get(f"/w/{ws['slug']}/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"] and ws["slug"] in r.headers["content-disposition"]
    raw = r.content
    assert KEY.encode() not in raw
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = set(z.namelist())
    assert {"README.txt", "workspace.json", "tags.csv", "projects/01-Export-study/project.json",
            "projects/01-Export-study/highlights.csv",
            "projects/01-Export-study/transcripts/01-Call-with-Joon.txt"} <= names
    assert z.read("projects/01-Export-study/transcripts/01-Call-with-Joon.txt").decode() == t["body"]
    index = json.loads(z.read("workspace.json"))
    assert index["workspace"]["slug"] == ws["slug"] and index["ai_settings"]["key_saved"] is True
    assert {(m["email"], m["role"]) for m in index["members"]} == {(MAIN_EMAIL, "owner"), (editor.email, "editor")}
    project = json.loads(z.read("projects/01-Export-study/project.json"))
    assert project["transcripts"][0]["body"] == t["body"]
    assert project["highlights"][0]["tags"] == ["export pain"]
    rows = list(csv.DictReader(io.StringIO(z.read("projects/01-Export-study/highlights.csv").decode("utf-8-sig"))))
    assert rows[0]["text"] == "the export button is hidden" and rows[0]["tags"] == "export pain"
    assert rows[0]["note"].startswith("'=")  # spreadsheet formulas are neutralised
    tags = list(csv.DictReader(io.StringIO(z.read("tags.csv").decode("utf-8-sig"))))
    assert tags[0]["name"] == "export pain" and tags[0]["highlight_count"] == "1"

    # logged: one audit entry, one access-log entry per transcript
    assert audit_rows("workspace.exported", workspace_id=ws["id"])[0].details["transcripts"] == 1
    log = client.get(f"/api/v1/workspaces/{ws['id']}/access-log").json()
    assert log[0]["via"] == "export" and log[0]["transcript_id"] == t["id"]

    # owners only; a read token works through the API
    assert editor.get(f"/w/{ws['slug']}/export").status_code == 403
    assert editor.get(f"/api/v1/workspaces/{ws['id']}/export").status_code == 403
    token = api_token(MAIN_EMAIL)
    r = TestClient(app).get(f"/api/v1/workspaces/{ws['id']}/export", headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 200 and zipfile.ZipFile(io.BytesIO(r.content)).testzip() is None
    assert "Download export" in client.get(f"/w/{ws['slug']}/settings").text
    assert editor.get(f"/w/{ws['slug']}/settings").status_code == 403


# --- workspace deletion --------------------------------------------------------------------------------------

def counts_for(ws_id, t_id, tag_id):
    with SessionLocal() as db:
        return (db.get(Workspace, ws_id) is not None, db.get(Transcript, t_id) is not None,
                db.scalar(select(func.count()).select_from(Highlight).where(Highlight.transcript_id == t_id)),
                db.get(Tag, tag_id) is not None)


def filled_workspace(client, name):
    ws, proj = make_project(client, name)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "To delete", "body": "P: please delete my data"}).json()
    client.post(f"/api/v1/projects/{proj['id']}/highlights",
                json={"transcript_id": t["id"], "start_offset": 3, "end_offset": 24})
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "gone"}).json()
    return ws, proj, t, tag


def test_owner_deletes_workspace_on_the_web(client, new_client):
    ws, proj, t, tag = filled_workspace(client, "Delete me")
    editor = new_client()
    add_member(client, ws, editor.email, "editor")

    assert editor.post(f"/w/{ws['slug']}/delete", data={"confirm": ws["slug"]}).status_code == 403
    r = client.post(f"/w/{ws['slug']}/delete", data={"confirm": "wrong"}, follow_redirects=False)
    assert r.status_code == 303 and "settings" in r.headers["location"]
    assert counts_for(ws["id"], t["id"], tag["id"]) == (True, True, 1, True)

    r = client.post(f"/w/{ws['slug']}/delete", data={"confirm": ws["slug"]}, follow_redirects=False)
    assert r.status_code == 303
    assert counts_for(ws["id"], t["id"], tag["id"]) == (False, False, 0, False)
    assert client.get(f"/w/{ws['slug']}").status_code == 404
    assert editor.get(f"/api/v1/workspaces/{ws['id']}").status_code == 404
    ev = audit_rows("workspace.deleted", workspace_id=ws["id"])[0]
    assert ev.actor_email == MAIN_EMAIL and ev.details["transcripts"] == 1 and ev.details["highlights"] == 1


def test_workspace_deletion_through_the_api(app, client, new_client):
    ws, proj, t, tag = filled_workspace(client, "API delete")
    editor = new_client()
    add_member(client, ws, editor.email, "editor")
    url = f"/api/v1/workspaces/{ws['id']}"
    assert editor.delete(url, params={"confirm": ws["slug"]}).status_code == 403
    read = TestClient(app, headers={"authorization": f"Bearer {api_token(MAIN_EMAIL)}"})
    assert read.delete(url, params={"confirm": ws["slug"]}).status_code == 403
    assert client.delete(url, params={"confirm": "nope"}).status_code == 422
    write = TestClient(app, headers={"authorization": f"Bearer {api_token(MAIN_EMAIL, 'write')}"})
    assert write.delete(url, params={"confirm": ws["slug"]}).status_code == 204
    assert counts_for(ws["id"], t["id"], tag["id"]) == (False, False, 0, False)
    assert audit_rows("workspace.deleted", workspace_id=ws["id"])[0].details["via"] == "API token"


# --- account deletion ----------------------------------------------------------------------------------------

def test_user_deletes_own_account(app, client):
    password = "another long password"
    user = signed_in_client(app, password=password)
    solo, _, solo_t, _ = filled_workspace(user, "Only mine")
    shared, _ = make_project(client, "Shared with user")
    add_member(client, shared, user.email, "editor")
    token = api_token(user.email)

    page = user.get("/account").text
    assert solo["name"] in page and "Delete my account" in page

    r = user.post("/account/delete", data={"password": password, "confirm": "yes"})
    assert "to confirm" in r.text
    r = user.post("/account/delete", data={"password": "wrong password!", "confirm": "delete my account"})
    assert "password is not right" in r.text
    assert user.get("/api/v1/me").status_code == 200

    r = user.post("/account/delete", data={"password": password, "confirm": "Delete my account"},
                  follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == user.email)) is None
        assert db.get(Workspace, solo["id"]) is None and db.get(Transcript, solo_t["id"]) is None
        assert db.get(Workspace, shared["id"]) is not None
    assert user.get("/api/v1/me").status_code == 401
    assert TestClient(app).get("/api/v1/me", headers={"authorization": f"Bearer {token}"}).status_code == 401
    assert TestClient(app, headers=ORIGIN).post(
        "/login", data={"email": user.email, "password": password}).status_code == 400
    assert user.email not in client.get(f"/w/{shared['slug']}/members").text
    # the shared workspace's owner sees why the member is gone; the server log has the account event
    assert audit_rows("account.deleted", workspace_id=shared["id"], target=user.email)
    assert audit_rows("account.deleted", target=user.email)
    assert audit_rows("workspace.deleted", workspace_id=solo["id"])[0].details["reason"] == "account deleted"


def test_only_owner_of_a_shared_workspace_cannot_delete_account(app, client, new_client):
    password = "another long password"
    user = signed_in_client(app, password=password)
    ws, _ = make_project(user, "Team space")
    other = new_client()
    add_member(user, ws, other.email, "viewer")
    assert "only owner" in user.get("/account").text
    r = user.post("/account/delete", data={"password": password, "confirm": "delete my account"})
    assert f"only owner of {ws['name']}" in r.text
    assert user.get("/api/v1/me").status_code == 200
    # after handing over ownership, it works and the workspace stays
    uid = other.get("/api/v1/me").json()["id"]
    user.post(f"/w/{ws['slug']}/members/{uid}/role", data={"role": "owner"}, follow_redirects=False)
    r = user.post("/account/delete", data={"password": password, "confirm": "delete my account"},
                  follow_redirects=False)
    assert r.status_code == 303
    assert other.get(f"/api/v1/workspaces/{ws['id']}").status_code == 200


# --- log retention ---------------------------------------------------------------------------------------------

def test_prune_logs_keeps_a_year(client, capsys):
    from app import cli
    with SessionLocal() as db:
        db.execute(text("INSERT INTO audit_events (created_at, action, target) VALUES "
                        "(now() - interval '400 days', 'login.success', 'old@example.com')"))
        db.execute(text("INSERT INTO transcript_views (created_at, workspace_id, via) VALUES "
                        "(now() - interval '400 days', gen_random_uuid(), 'web')"))
        db.commit()
        before_recent = db.scalar(select(func.count()).select_from(AuditEvent)
                                  .where(AuditEvent.created_at > func.now() - text("interval '1 day'")))
    with pytest.raises(SystemExit):
        cli.main(["prune-logs", "--days", "30"])
    cli.main(["prune-logs"])
    assert "Deleted 1 audit log and 1 transcript access log entries" in capsys.readouterr().out
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.target == "old@example.com")) == 0
        assert db.scalar(select(func.count()).select_from(TranscriptView)
                         .where(TranscriptView.created_at < func.now() - text("interval '300 days'"))) == 0
        assert db.scalar(select(func.count()).select_from(AuditEvent)
                         .where(AuditEvent.created_at > func.now() - text("interval '1 day'"))) >= before_recent


# --- HTTPS ----------------------------------------------------------------------------------------------------

def test_hsts_only_over_https(app, client):
    assert "strict-transport-security" not in TestClient(app).get("/healthz").headers
    r = TestClient(app, base_url="https://testserver").get("/healthz")
    assert r.headers["strict-transport-security"] == "max-age=31536000"

"""Accounts and access: setup, log in/out, invites, roles, API tokens, cross-site posts and the MCP server."""
import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.exceptions import ToolError

from app import auth
from app.mcp_server import mcp
from tests.conftest import MAIN_EMAIL, MAIN_PASSWORD, ORIGIN
from tests.helpers import api_token, make_project


def anon(app):
    return TestClient(app, headers=ORIGIN)


def add_member(owner, ws, email, role):
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": email, "role": role}, follow_redirects=False)
    assert r.status_code == 303, r.text


# --- setup, log in, log out -------------------------------------------------------------------------

def test_setup_only_once_and_signed_out_redirects(app, client):
    c = anon(app)
    assert c.get("/setup", follow_redirects=False).headers["location"].startswith("/login")
    r = c.post("/setup", data={"email": "second@example.com", "password": "x" * 12}, follow_redirects=False)
    assert r.headers["location"].startswith("/login")
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert c.get("/api/v1/workspaces").status_code == 401


def test_setup_errors_show_the_form_again(app, client, monkeypatch):
    """A wrong setup token or a short password shows the form with the message, not a server error."""
    from pydantic import SecretStr

    from app.config import get_settings
    monkeypatch.setattr(auth, "user_count", lambda db: 0)  # as on a fresh server
    monkeypatch.setattr(get_settings(), "setup_token", SecretStr("the-right-token"))
    c = anon(app)
    r = c.post("/setup", data={"email": "new@example.com", "name": "New", "password": "x" * 12,
                               "setup_token": "wrong"})
    assert r.status_code == 400 and "does not match SETUP_TOKEN" in r.text and 'value="New"' in r.text
    r = c.post("/setup", data={"email": "new@example.com", "name": "New", "password": "short",
                               "setup_token": "the-right-token"})
    assert r.status_code == 400 and "new@example.com" in r.text


def test_login_logout_and_wrong_password(app, client):
    c = anon(app)
    r = c.post("/login", data={"email": MAIN_EMAIL.upper(), "password": "nope nope nope"})
    assert r.status_code == 400 and "match" in r.text
    r = c.post("/login", data={"email": MAIN_EMAIL.upper(), "password": MAIN_PASSWORD, "next": "//evil.example"},
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert c.get("/api/v1/me").json()["email"] == MAIN_EMAIL
    c.post("/logout")
    assert c.get("/api/v1/me").status_code == 401


def test_login_throttle(app, client):
    c = anon(app)
    email = "throttled@example.com"
    for _ in range(auth.throttle.limit):
        c.post("/login", data={"email": email, "password": "wrong password!"})
    r = c.post("/login", data={"email": email, "password": "wrong password!"})
    assert r.status_code == 429
    auth.throttle.reset(f"e:{email}")
    auth.throttle.reset("ip:testclient")


def test_signup_is_invite_only_by_default(app, client):
    c = anon(app)
    assert c.get("/signup", follow_redirects=False).headers["location"].startswith("/login")
    r = c.post("/signup", data={"email": "drive-by@example.com", "password": "long enough pw"}, follow_redirects=False)
    assert r.headers["location"].startswith("/login")
    assert c.get("/api/v1/me").status_code == 401


def test_password_change_logs_out_other_sessions(app, new_client):
    a = new_client(password="first password!")
    b = TestClient(app, headers=ORIGIN)
    b.post("/login", data={"email": a.email, "password": "first password!"})
    assert b.get("/api/v1/me").status_code == 200
    r = a.post("/account/password", data={"current": "first password!", "new": "second password!"}, follow_redirects=False)
    assert r.status_code == 303
    assert a.get("/api/v1/me").status_code == 200
    assert b.get("/api/v1/me").status_code == 401
    short = a.post("/account/password", data={"current": "second password!", "new": "short"})
    assert "at least" in short.text


# --- invites ------------------------------------------------------------------------------------------------

def test_invite_link_flow_with_email_lock(app, client):
    ws, _ = make_project(client)
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "invitee@example.com", "role": "viewer"})
    link = re.search(r"http://testserver(/invite/[\w-]+)", r.text).group(1)
    c = anon(app)
    assert "invitee@example.com" in c.get(link).text
    token = link.rsplit("/", 1)[1]
    r = c.post("/signup", data={"email": "someone-else@example.com", "password": "invitee password",
                                "name": "Ivy", "invite": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/w/{ws['slug']}"
    me = c.get("/api/v1/me").json()
    assert me["email"] == "invitee@example.com"  # the invite's address wins
    assert [(w["slug"], w["role"]) for w in me["workspaces"]] == [(ws["slug"], "viewer")]
    # used once only
    assert anon(app).get(link).status_code == 404


def test_invite_for_other_address_is_refused(app, client, new_client):
    ws, _ = make_project(client)
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "only-me@example.com", "role": "editor"})
    link = re.search(r"http://testserver(/invite/[\w-]+)", r.text).group(1)
    other = new_client()
    other.post(link)
    assert all(w["slug"] != ws["slug"] for w in other.get("/api/v1/me").json()["workspaces"])


def test_open_invite_accepted_by_existing_account(app, client, new_client):
    ws, _ = make_project(client)
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "editor"})
    link = re.search(r"http://testserver(/invite/[\w-]+)", r.text).group(1)
    other = new_client()
    r = other.post(link, follow_redirects=False)
    assert r.headers["location"].startswith(f"/w/{ws['slug']}?")
    assert any(w["slug"] == ws["slug"] and w["role"] == "editor" for w in other.get("/api/v1/me").json()["workspaces"])


def test_an_open_invite_lets_in_one_person_when_two_use_it_at_once(app, client, new_client):
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import User
    ws, _ = make_project(client)
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "editor"})
    raw = re.search(r"http://testserver/invite/([\w-]+)", r.text).group(1)
    a, b = new_client(), new_client()
    with SessionLocal() as one, SessionLocal() as two:  # both loaded the link before either accepted
        inv1, inv2 = auth.find_invite(one, raw), auth.find_invite(two, raw)
        u1 = one.scalar(select(User).where(User.email == a.email))
        u2 = two.scalar(select(User).where(User.email == b.email))
        auth.accept_invite(one, inv1, u1)
        with pytest.raises(ValueError, match="already used"):
            auth.accept_invite(two, inv2, u2)
        two.rollback()
        assert auth.member_role(two, u2, ws["id"]) is None


def test_password_asked_again_counts_with_the_log_in_throttle(app, new_client):
    c = new_client(password="another long password")
    for _ in range(auth.throttle.limit):
        r = c.post("/account/password", data={"current": "a wrong guess", "new": "x" * 16})
        assert "Your current password is not right." in r.text
    # now even the right password is refused here, on the delete form, and at log-in
    r = c.post("/account/password", data={"current": "another long password", "new": "x" * 16})
    assert "Too many wrong passwords" in r.text
    r = c.post("/account/delete", data={"password": "another long password", "confirm": "delete my account"})
    assert "Too many wrong passwords" in r.text
    r = anon(app).post("/login", data={"email": c.email, "password": "another long password"})
    assert r.status_code == 429


# --- roles ----------------------------------------------------------------------------------------------------

@pytest.fixture
def shared(client, new_client):
    ws, proj = make_project(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "Call", "body": "Speaker: the export is slow and painful"}).json()
    viewer, editor, outsider = new_client(), new_client(), new_client()
    add_member(client, ws, viewer.email, "viewer")
    add_member(client, ws, editor.email, "editor")
    return dict(ws=ws, proj=proj, t=t, viewer=viewer, editor=editor, outsider=outsider)


def test_outsider_sees_nothing(shared):
    o, ws, proj, t = shared["outsider"], shared["ws"], shared["proj"], shared["t"]
    assert all(w["id"] != ws["id"] for w in o.get("/api/v1/workspaces").json())
    assert o.get(f"/api/v1/workspaces/{ws['id']}").status_code == 404
    assert o.get(f"/api/v1/projects/{proj['id']}").status_code == 404
    assert o.get(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}").status_code == 404
    assert o.get(f"/api/v1/projects/{proj['id']}/search", params={"q": "export"}).status_code == 404
    assert o.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "x", "body": "y"}).status_code == 404
    assert o.get(f"/w/{ws['slug']}").status_code == 404
    assert o.get(f"/p/{proj['id']}").status_code == 404
    assert o.get(f"/p/{proj['id']}/t/{t['id']}").status_code == 404
    assert o.post(f"/p/{proj['id']}/transcripts/paste", data={"title": "x", "body": "y"}).status_code == 404


def test_viewer_reads_but_cannot_write(shared):
    v, ws, proj, t = shared["viewer"], shared["ws"], shared["proj"], shared["t"]
    assert v.get(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}").status_code == 200
    assert v.get(f"/api/v1/projects/{proj['id']}/search", params={"q": "export"}).json()
    assert v.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "x", "body": "y"}).status_code == 403
    assert v.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "x"}).status_code == 403
    page = v.get(f"/p/{proj['id']}/t/{t['id']}")
    assert page.status_code == 200 and "transcript.js" not in page.text
    assert v.post(f"/p/{proj['id']}/transcripts/paste", data={"title": "x", "body": "y"}).status_code == 403
    assert v.get(f"/w/{ws['slug']}/members").status_code == 200
    assert v.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "owner"}).status_code == 403


def test_editor_writes_but_cannot_manage(shared):
    e, ws, proj = shared["editor"], shared["ws"], shared["proj"]
    r = e.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "Editor's", "body": "Speaker: hi"})
    assert r.status_code == 201
    assert e.put(f"/api/v1/workspaces/{ws['id']}/ai-settings",
                 json={"provider": "anthropic", "api_key": "sk-test"}).status_code == 403
    assert e.post(f"/w/{ws['slug']}/members/invite", data={"email": "", "role": "editor"}).status_code == 403


def test_owner_manages_members_and_keeps_one_owner(client, shared):
    ws, viewer = shared["ws"], shared["viewer"]
    me = client.get("/api/v1/me").json()
    vid = viewer.get("/api/v1/me").json()["id"]
    client.post(f"/w/{ws['slug']}/members/{vid}/role", data={"role": "editor"})
    assert viewer.post(f"/api/v1/projects/{shared['proj']['id']}/transcripts",
                       json={"title": "now editor", "body": "x"}).status_code == 201
    r = client.post(f"/w/{ws['slug']}/members/{me['id']}/remove", follow_redirects=True)
    assert "at least one owner" in r.text
    r = client.post(f"/w/{ws['slug']}/members/{me['id']}/role", data={"role": "viewer"}, follow_redirects=True)
    assert "at least one owner" in r.text
    client.post(f"/w/{ws['slug']}/members/{vid}/remove")
    assert viewer.get(f"/api/v1/workspaces/{ws['id']}").status_code == 404
    # anyone can leave
    editor = shared["editor"]
    eid = editor.get("/api/v1/me").json()["id"]
    editor.post(f"/w/{ws['slug']}/members/{eid}/remove")
    assert editor.get(f"/api/v1/workspaces/{ws['id']}").status_code == 404


# --- API tokens and cross-site posts ----------------------------------------------------------------------

def test_bearer_tokens_and_scopes(app, client):
    ws, proj = make_project(client)
    c = TestClient(app)  # no cookies, no Origin
    read = api_token(MAIN_EMAIL, "read")
    write = api_token(MAIN_EMAIL, "write")
    h = lambda t: {"authorization": f"Bearer {t}"}  # noqa: E731
    assert c.get(f"/api/v1/projects/{proj['id']}", headers=h(read)).status_code == 200
    body = {"title": "via token", "body": "Speaker: hello"}
    assert c.post(f"/api/v1/projects/{proj['id']}/transcripts", json=body, headers=h(read)).status_code == 403
    assert c.post(f"/api/v1/projects/{proj['id']}/transcripts", json=body, headers=h(write)).status_code == 201
    assert c.get("/api/v1/me", headers=h("vd_not-a-real-token")).status_code == 401
    assert c.get("/api/v1/me", headers=h(read)).json()["token_scope"] == "read"


def test_token_created_and_revoked_in_account_page(client):
    r = client.post("/account/tokens", data={"name": "laptop", "scope": "read"})
    raw = re.search(r"(vd_[\w-]+)", r.text).group(1)
    assert TestClient(client.app).get("/api/v1/me", headers={"authorization": f"Bearer {raw}"}).status_code == 200
    tid = re.search(r'/account/tokens/([0-9a-f-]{36})/delete', r.text).group(1)
    client.post(f"/account/tokens/{tid}/delete")
    assert TestClient(client.app).get("/api/v1/me", headers={"authorization": f"Bearer {raw}"}).status_code == 401


def test_cross_site_posts_are_refused(client):
    cookies = dict(client.cookies)
    evil = TestClient(client.app, cookies=cookies, headers={"origin": "https://evil.example"})
    assert evil.post("/workspaces", data={"name": "pwned"}).status_code == 403
    bare = TestClient(client.app, cookies=cookies)
    assert bare.post("/api/v1/workspaces", json={"name": "x", "slug": "x-bare"}).status_code == 403
    ok = TestClient(client.app, cookies=cookies, headers={"referer": "http://testserver/w/abc"})
    assert ok.post("/api/v1/workspaces", json={"name": "ok", "slug": "ok-referer"}).status_code == 201
    r = client.get("/")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"


# --- MCP server ------------------------------------------------------------------------------------------------

def mcp_call(name, **args):
    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool(name, args)).data
    return asyncio.run(go())


def test_mcp_needs_a_token_and_sees_only_own_workspaces(client, new_client, monkeypatch):
    ws, proj = make_project(client, "Owner only")
    client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "secret", "body": "Speaker: zebra crossing"})
    monkeypatch.delenv("VAUNDRO_TOKEN", raising=False)
    with pytest.raises(ToolError, match="Not signed in"):
        mcp_call("list_projects")
    other = new_client()
    monkeypatch.setenv("VAUNDRO_TOKEN", api_token(other.email))
    assert mcp_call("list_projects")["workspaces"] == []
    assert mcp_call("search", query="zebra")["results"] == []
    with pytest.raises(ToolError):
        mcp_call("list_transcripts", project_id=proj["id"])
    with pytest.raises(ToolError):
        mcp_call("list_projects", workspace=ws["slug"])
    monkeypatch.setenv("VAUNDRO_TOKEN", api_token(MAIN_EMAIL))
    assert mcp_call("search", query="zebra")["results"]


# --- CLI ---------------------------------------------------------------------------------------------------------

def test_cli_create_user_add_member_and_reset(app, client, monkeypatch, capsys):
    import io

    from app import cli
    ws, _ = make_project(client)
    monkeypatch.setattr("sys.stdin", io.StringIO("cli user password\n"))
    cli.main(["create-user", "cli@example.com", "--name", "CLI"])
    cli.main(["add-member", ws["slug"], "cli@example.com", "--role", "viewer"])
    c = anon(app)
    c.post("/login", data={"email": "cli@example.com", "password": "cli user password"})
    assert any(w["slug"] == ws["slug"] and w["role"] == "viewer" for w in c.get("/api/v1/me").json()["workspaces"])
    monkeypatch.setattr("sys.stdin", io.StringIO("a brand new password\n"))
    cli.main(["reset-password", "cli@example.com"])
    assert c.get("/api/v1/me").status_code == 401
    cli.main(["create-token", "cli@example.com", "--scope", "read"])
    assert "vd_" in capsys.readouterr().out


def test_cookie_is_secure_when_base_url_is_https(app, client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "base_url", "https://research.example.com")
    c = TestClient(app, headers={"origin": "https://research.example.com"})
    r = c.post("/login", data={"email": MAIN_EMAIL, "password": MAIN_PASSWORD}, follow_redirects=False)
    assert r.status_code == 303 and "secure" in r.headers["set-cookie"].lower()


def test_throttle_forgets_addresses_whose_tries_ran_out():
    from collections import deque
    t = auth.LoginThrottle(limit=3, window=60)
    t._fails.update({f"ip:{n}": deque() for n in range(50_001)})  # many addresses, all long done
    t.fail("ip:new")
    assert list(t._fails) == ["ip:new"]

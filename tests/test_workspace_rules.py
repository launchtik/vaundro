"""Sign-in rules an owner sets for a workspace (app/workspace_rules.py): required two-factor sign-in, and the
email domains that may join. Plan feature "workspace_rules": Team and Business on the hosted service."""
import re

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app import auth, demo_mode, two_factor, workspace_rules
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, User, Workspace
from tests.conftest import ORIGIN
from tests.helpers import api_token, make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_private_projects import join
from tests.test_two_factor import turn_on
from tests.test_email import mail_on  # noqa: F401

HTML = {"accept": "text/html"}


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("workspace-rules-test-secret"))
    two_factor.code_throttle._fails.clear()
    yield
    two_factor.code_throttle._fails.clear()


def ws_row(ws_id) -> Workspace:
    with SessionLocal() as db:
        ws = db.get(Workspace, ws_id)
        db.expunge(ws)
        return ws


def actions(ws_id):
    with SessionLocal() as db:
        return [a for (a,) in db.execute(select(AuditEvent.action).where(AuditEvent.workspace_id == ws_id)
                                         .order_by(AuditEvent.id))]


def open_link(owner, slug, role="editor"):
    """Make an invite link anyone can use; returns its token."""
    r = owner.post(f"/w/{slug}/members/invite", data={"email": "", "role": role})
    return re.search(r"/invite/([A-Za-z0-9_-]{20,})", r.text).group(1)


# --- domains: parsing ---------------------------------------------------------------------------------

def test_parse_domains():
    assert workspace_rules.parse_domains(" Acme.COM, @partner.co.uk\nacme.com;  xn--bcher-kva.example. ") == [
        "acme.com", "partner.co.uk", "xn--bcher-kva.example"]
    assert workspace_rules.parse_domains("") == []
    for bad in ("bob@acme.com", "acme", "-acme.com", "acme..com", "a_b.com", "acme.123", "acme.com/x"):
        with pytest.raises(ValueError):
            workspace_rules.parse_domains(bad)
    with pytest.raises(ValueError, match="up to 20"):
        workspace_rules.parse_domains(" ".join(f"d{i}.example" for i in range(21)))


def test_matching_is_exact():
    ws = Workspace(name="Acme", slug="acme", email_domains="acme.com partner.org")
    assert workspace_rules.domain_allowed(ws, "Bob@ACME.com")
    assert not workspace_rules.domain_allowed(ws, "bob@mail.acme.com")
    assert not workspace_rules.domain_allowed(ws, "bob@acme.com.evil.net")
    assert workspace_rules.join_problem(ws, "eve@other.net") == (
        "Acme only takes people with an email address at acme.com or partner.org.")
    assert workspace_rules.domain_allowed(Workspace(name="Open", slug="open"), "anyone@anywhere.net")


# --- requiring two-factor sign-in ---------------------------------------------------------------------

def test_requiring_two_factor(app, client, new_client):
    owner = new_client()
    ws, proj = make_project(owner, "Rules study")
    member = new_client()
    join(ws["id"], member.email, "editor")
    token = api_token(member.email)
    api = TestClient(app, headers={"authorization": f"Bearer {token}"})
    settings = f"/w/{ws['slug']}/settings"

    # the owner must have it on first, so turning the rule on never shuts them out
    page = owner.get(settings).text
    assert "Sign-in rules" in page and "turn on two-factor sign-in for your own account" in page
    r = owner.post(f"{settings}/two-factor", data={"require": "on"})
    assert "Turn on two-factor sign-in for your own account first" in r.text
    assert not ws_row(ws["id"]).require_two_factor

    turn_on(owner)
    page = owner.get(settings).text
    assert member.email in page and "can't open the workspace until they turn it on" in page
    r = owner.post(f"{settings}/two-factor", data={"require": "on"})
    assert "1 member can" in r.text and "open it until they turn it on" in r.text
    assert ws_row(ws["id"]).require_two_factor
    assert "workspace.two_factor_required" in actions(ws["id"])

    # the member without it: every page, the API and MCP treat the workspace as closed, without deleting anything
    for path in (f"/w/{ws['slug']}", f"/p/{proj['id']}", f"/w/{ws['slug']}/members"):
        r = member.get(path, headers=HTML, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/account?"), (path, r.status_code)
        assert r.headers["location"].endswith("#two-factor")
    page = member.get("/account").text
    assert ws["name"] in page and "requires two-factor sign-in. Set it up below" in page
    assert "needs two-factor sign-in to open" in page
    assert "requires two-factor sign-in" in member.get("/?all=1").text
    r = member.post(f"/p/{proj['id']}/edit", data={"name": "Hijacked"}, headers=HTML)
    assert r.status_code == 403
    r = api.get(f"/api/v1/projects/{proj['id']}")
    assert r.status_code == 403 and "requires two-factor sign-in" in r.json()["detail"]
    assert ws["id"] not in [w["id"] for w in api.get("/api/v1/workspaces").json()]
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == member.email))
        assert auth.workspace_ids_for(db, u) == [] or ws["id"] not in map(str, auth.workspace_ids_for(db, u))
        assert auth.role_in(db, u, ws["id"]) is None and auth.member_role(db, u, ws["id"]) == "editor"
        assert [w.slug for w in auth.closed_workspaces_for(db, u)] == [ws["slug"]]

    # someone who isn't a member still just gets "not found", as before
    outsider = new_client()
    assert outsider.get(f"/p/{proj['id']}", headers=HTML).status_code == 404

    # once the member turns it on, everything opens again
    turn_on(member)
    assert member.get(f"/p/{proj['id']}").status_code == 200
    assert api.get(f"/api/v1/projects/{proj['id']}").status_code == 401  # turning it on ended the old tokens
    api = TestClient(app, headers={"authorization": f"Bearer {api_token(member.email)}"})
    assert api.get(f"/api/v1/projects/{proj['id']}").status_code == 200
    assert ws["id"] in [w["id"] for w in api.get("/api/v1/workspaces").json()]

    # a member may turn theirs off (with a warning); an owner can't while the rule is on
    page = member.get("/account").text
    assert "If you turn yours off, you can't open" in page
    page = owner.get("/account").text
    assert "so you can't turn yours off" in page and 'action="/account/2fa/disable"' not in page
    r = owner.post("/account/2fa/disable", data={"password": "another long password", "code": "000000"})
    assert "which requires two-factor sign-in" in r.text
    with SessionLocal() as db:
        assert db.scalar(select(User.totp_enabled_at).where(User.email == owner.email)) is not None

    # turning the rule off is always allowed
    r = owner.post(f"{settings}/two-factor", data={"require": "off"})
    assert "no longer required" in r.text and not ws_row(ws["id"]).require_two_factor
    assert "workspace.two_factor_not_required" in actions(ws["id"])


def test_viewers_and_new_members_are_held_to_it(app, client, new_client):
    owner = new_client()
    ws, proj = make_project(owner, "Viewer study")
    turn_on(owner)
    owner.post(f"/w/{ws['slug']}/settings/two-factor", data={"require": "on"})
    viewer = new_client()
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": viewer.email, "role": "viewer"})
    assert f"Added {viewer.email}" in r.text
    r = viewer.get(f"/p/{proj['id']}", headers=HTML, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/account?")
    # an invite link to a workspace they're already in (closed or not) adds nothing
    link = open_link(owner, ws["slug"])
    viewer.post(f"/invite/{link}", follow_redirects=False)
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == viewer.email))
        assert auth.member_role(db, u, ws["id"]) == "viewer"


def test_inbox_holds_notes_from_a_closed_workspace(app, client, new_client):
    """A mention keeps its words out of the inbox while the workspace is closed to the person mentioned."""
    from tests.test_comments import join as join_named, notes
    owner = new_client()
    ws, proj = make_project(owner, "Inbox study")
    member = new_client()
    uid = join_named(ws["id"], member.email, "editor", "Rae Moon")
    r = owner.post(f"/p/{proj['id']}/reports", data={"title": "Readout"}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    r = owner.post(f"/p/{proj['id']}/comments", data={"on": f"report:{rid}", "body": "@Rae Moon look here"},
                   follow_redirects=False)
    assert r.status_code == 303
    assert "look here" in member.get("/inbox").text
    turn_on(owner)
    owner.post(f"/w/{ws['slug']}/settings/two-factor", data={"require": "on"})
    assert "look here" not in member.get("/inbox").text
    assert member.get(f"/inbox/{notes(uid)[0].id}", follow_redirects=False).status_code == 404
    turn_on(member)
    assert "look here" in member.get("/inbox").text


def test_no_email_from_a_closed_workspace(app, client, new_client, mail_on):
    """Mention emails and the weekly digest skip people the workspace is closed to, as the inbox does."""
    from tests.test_comments import person, post
    from tests.test_notify_email import next_run, owner_settings, run, to
    owner = new_client()
    ws, proj = make_project(owner, "Email study")
    ed = person(new_client, ws, "editor", "Jae Kim")
    r = owner.post(f"/p/{proj['id']}/reports", data={"title": "Readout"}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    turn_on(owner)
    owner.post(f"/w/{ws['slug']}/settings/two-factor", data={"require": "on"})
    mail_on.clear()
    post(owner, proj["id"], f"report:{rid}", "@Jae Kim look here")
    assert to(mail_on, ed) == []
    at = next_run()
    r = owner_settings(owner, ws["slug"], digest_enabled="on", digest_weekday=str(at.weekday()))
    assert r.status_code == 303, r.text
    run(at)
    assert to(mail_on, ed) == [] and len(to(mail_on, owner)) == 1
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == ed.email))
        assert workspace_rules.closed_to(db.get(Workspace, ws["id"]), u)


# --- email domains ------------------------------------------------------------------------------------

def test_email_domains(app, client, new_client):
    owner = new_client("owner@acme.test")
    ws, proj = make_project(owner, "Domain study")
    old_member = new_client("contractor@elsewhere.test")
    join(ws["id"], old_member.email, "viewer")
    settings = f"/w/{ws['slug']}/settings"

    r = owner.post(f"{settings}/email-domains", data={"domains": "not a domain!"})
    assert "Not saved." in r.text and ws_row(ws["id"]).email_domains is None
    r = owner.post(f"{settings}/email-domains", data={"domains": "Acme.test\n@partner.test"})
    assert "Only addresses at acme.test, partner.test can join" in r.text
    assert "1 current member is outside them" in r.text
    assert ws_row(ws["id"]).email_domains == "acme.test partner.test"
    assert "workspace.email_domains_changed" in actions(ws["id"])
    page = owner.get(settings).text
    assert "contractor@elsewhere.test" in page and "Already members with an address outside" in page
    # people already in stay
    assert old_member.get(f"/p/{proj['id']}").status_code == 200

    # invites by email, and adding an existing account, keep to the domains
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": "eve@other.test", "role": "editor"})
    assert "only takes people with an email address at acme.test or partner.test" in r.text
    outsider = new_client("someone@other.test")
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": outsider.email, "role": "editor"})
    assert "only takes people with an email address" in r.text
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": "eve@mail.acme.test", "role": "editor"})
    assert "only takes people" in r.text
    insider = new_client("ally@partner.test")
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": insider.email, "role": "editor"})
    assert f"Added {insider.email}" in r.text

    # an open invite link only works for addresses at the domains
    link = open_link(owner, ws["slug"])
    r = outsider.post(f"/invite/{link}")
    assert "only takes people with an email address" in r.text
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == outsider.email))
        assert auth.member_role(db, u, ws["id"]) is None
    colleague = new_client("sam@acme.test")
    r = colleague.post(f"/invite/{link}")
    assert "Welcome to" in r.text

    # an empty list lets anyone the owners invite join again
    r = owner.post(f"{settings}/email-domains", data={"domains": ""})
    assert "Anyone you invite can join" in r.text and ws_row(ws["id"]).email_domains is None
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": outsider.email, "role": "viewer"})
    assert f"Added {outsider.email}" in r.text


def test_only_owners_set_rules(app, client, new_client):
    owner = new_client()
    ws, _ = make_project(owner, "Owners only")
    editor = new_client()
    join(ws["id"], editor.email, "editor")
    turn_on(editor)
    assert editor.post(f"/w/{ws['slug']}/settings/two-factor", data={"require": "on"}).status_code == 403
    assert editor.post(f"/w/{ws['slug']}/settings/email-domains", data={"domains": "x.test"}).status_code == 403
    assert not ws_row(ws["id"]).require_two_factor and ws_row(ws["id"]).email_domains is None


def test_demo_blocks_the_rules():
    assert demo_mode.blocked("POST", "/w/demo-1/settings/two-factor")
    assert demo_mode.blocked("POST", "/w/demo-1/settings/email-domains")


# --- hosted plans -------------------------------------------------------------------------------------

def test_hosted_plans(client, hosted):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    settings = f"/w/{ws['slug']}/settings"
    page = client.get(settings).text
    assert "Team plan</span>" in page and "Rules already on stay on" in page
    r = client.post(f"{settings}/two-factor", data={"require": "on"})
    assert "are on the Team and Business plans" in r.text and not ws_row(ws["id"]).require_two_factor
    r = client.post(f"{settings}/email-domains", data={"domains": "acme.test"})
    assert "are on the Team and Business plans" in r.text and ws_row(ws["id"]).email_domains is None
    # making a rule less strict is always allowed: domains left from a Team plan can be removed on Starter
    with SessionLocal() as db:
        db.get(Workspace, ws["id"]).email_domains = "acme.test"
        db.commit()
    assert "Anyone you invite can join" in client.post(f"{settings}/email-domains", data={"domains": ""}).text
    assert ws_row(ws["id"]).email_domains is None

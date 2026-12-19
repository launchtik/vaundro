"""Client portals (app/portals.py, app/portals_web.py, master plan step 78)."""
import re
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import mail, portals
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, Notification, PortalItem, PortalView
from tests.conftest import ORIGIN
from tests.test_billing import hosted, main_user_id, new_ws, put_on_plan  # noqa: F401
from tests.test_private_projects import join
from tests.test_report_branding_approval import _approval
from tests.test_report_collab import study  # noqa: F401
from tests.test_security_hardening import PUBLIC, _fill, _walk


def _portal(client, ws, name="Northwind"):
    r = client.post(f"/w/{ws['slug']}/portals", data={"name": name}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"].split("?")[0]


def _invite(client, base, email="dana@northwind.example", name="Dana"):
    r = client.post(f"{base}/people", data={"email": email, "name": name})
    assert r.status_code == 200, r.text
    return re.search(r"http://testserver(/portal/signin/[A-Za-z0-9_-]+)", r.text).group(1)


def _publish(client, base, rid):
    return client.post(f"{base}/items", data={"report_id": rid}, follow_redirects=False)


def _client_in(app, link) -> TestClient:
    c = TestClient(app, headers=ORIGIN)
    assert "Sign in as dana@northwind.example" in c.get(link).text  # a button, so mail scanners don't use it
    r = c.post(link, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/portal"
    return c


def _item_id(rid):
    with SessionLocal() as db:
        return db.scalar(select(PortalItem.id).where(PortalItem.report_id == rid, PortalItem.revoked_at.is_(None)))


def test_publish_read_comment_and_log(app, client, study):
    ws, pid, rid = study["ws"], study["pid"], study["rid"]
    base = _portal(client, ws)
    link = _invite(client, base)
    assert _publish(client, base, rid).status_code == 303
    dana = _client_in(app, link)
    assert dana.post(link, follow_redirects=False).status_code == 404  # a link works once

    home = dana.get("/portal")
    assert home.status_code == 200 and "Onboarding readout" in home.text and "Northwind" in home.text
    iid = _item_id(rid)
    page = dana.get(f"/portal/r/{iid}")
    assert page.status_code == 200 and "Nobody owns the import" in page.text
    assert "Mina Park" not in page.text and "Participant 1" in page.text  # names hidden, as on shared links
    assert page.headers["x-robots-tag"] == "noindex, nofollow"

    r = dana.post(f"/portal/r/{iid}/comments", data={"body": "Can we see the March numbers?"},
                  follow_redirects=False)
    assert r.status_code == 303
    assert "Can we see the March numbers?" in dana.get(f"/portal/r/{iid}").text
    # the team sees it in the report's discussion and in the inbox
    assert "Dana (Northwind)" in client.get(f"/p/{pid}/r/{rid}").text
    inbox = client.get("/inbox").text
    assert "Dana (Northwind) commented on the report" in inbox
    # a workspace comment on the report is not shown to the client
    client.post(f"/p/{pid}/comments", data={"on": f"report:{rid}", "body": "Internal: don't share March yet"})
    assert "Internal" not in dana.get(f"/portal/r/{iid}").text

    owner = client.get(base).text
    assert "dana@northwind.example" in owner and "Every view" in owner
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PortalView).where(PortalView.item_id == iid)) == 3
        assert db.scalar(select(func.count()).select_from(Notification).where(Notification.kind == "client")) >= 1
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == ws["id"])))
    assert {"portal.created", "portal.person_invited", "portal.report_published"} <= actions


def test_portal_people_reach_nothing_but_the_portal(app, client, study):
    ws, rid = study["ws"], study["rid"]
    base = _portal(client, ws)
    link = _invite(client, base)
    _publish(client, base, rid)
    dana = _client_in(app, link)
    raw = dana.cookies.get(portals.COOKIE)
    assert raw
    # the cookie, sent everywhere, as the portal cookie, as a session cookie and as an API token
    probe = TestClient(app, headers={**ORIGIN, "cookie": f"{portals.COOKIE}={raw}; vaundro_session={raw}"})
    opened = set()
    for r in _walk(app.routes):
        path = getattr(r, "path", None)
        if not path or path.startswith(("/static", "/portal")):
            continue
        for method in sorted(getattr(r, "methods", None) or ()):
            if method in ("HEAD", "OPTIONS"):
                continue
            resp = probe.request(method, _fill(path), follow_redirects=False)
            assert resp.status_code < 500, (method, path)
            if 200 <= resp.status_code < 300:
                opened.add((method, path))
    assert opened <= PUBLIC, sorted(opened - PUBLIC)
    bearer = TestClient(app, headers={"authorization": f"Bearer {raw}"})
    assert bearer.get(f"/api/v1/workspaces/{ws['id']}").status_code == 401
    assert bearer.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code in (401, 404)
    # and a workspace member's session doesn't open the portal
    assert client.get("/portal").status_code == 401


def test_revoking_works_at_once(app, client, study):
    ws, rid = study["ws"], study["rid"]
    base = _portal(client, ws)
    dana = _client_in(app, _invite(client, base))
    _publish(client, base, rid)
    iid = _item_id(rid)
    assert dana.get(f"/portal/r/{iid}").status_code == 200
    client.post(f"{base}/items/{iid}/remove")
    assert dana.get(f"/portal/r/{iid}").status_code == 404
    assert dana.post(f"/portal/r/{iid}/comments", data={"body": "hi"}).status_code == 404
    assert "Onboarding readout" not in dana.get("/portal").text

    with SessionLocal() as db:
        pid_ = db.scalar(select(PortalItem.portal_id).where(PortalItem.id == iid))
        person = db.scalar(select(portals.PortalPerson).where(portals.PortalPerson.portal_id == pid_))
    client.post(f"{base}/people/{person.id}/remove")
    assert dana.get("/portal").status_code == 401

    other = _client_in(app, _invite(client, base))  # invited again, then the portal closes
    assert other.get("/portal").status_code == 200
    client.post(f"{base}/close")
    assert other.get("/portal").status_code == 401
    assert client.post(f"{base}/people", data={"email": "x@y.example"}, follow_redirects=False).status_code == 303


def test_deleting_a_report_takes_it_out_for_good(app, client, study):
    ws, pid, rid = study["ws"], study["pid"], study["rid"]
    base = _portal(client, ws)
    _invite(client, base)
    _publish(client, base, rid)
    iid = _item_id(rid)
    client.post(f"/p/{pid}/r/{rid}/delete")
    with SessionLocal() as db:
        assert db.get(PortalItem, iid) is None or db.get(PortalItem, iid).revoked_at is not None


def test_approval_holds_portal_reports(app, client, study, new_client):
    ws, pid, rid = study["ws"], study["pid"], study["rid"]
    base = _portal(client, ws)
    dana = _client_in(app, _invite(client, base))
    _publish(client, base, rid)
    iid = _item_id(rid)
    rv = new_client()
    _approval(client, ws, join(ws["id"], rv.email, "viewer"))
    assert dana.get(f"/portal/r/{iid}").status_code == 404  # held until approved
    other = _portal(client, ws, "Contoso")
    r = _publish(client, other, rid)
    assert "needs%20a%20reviewer" in r.headers["location"]
    rv.post(f"/p/{pid}/r/{rid}/approve")
    assert dana.get(f"/portal/r/{iid}").status_code == 200


def test_owners_only(client, study, new_client):
    ws = study["ws"]
    base = _portal(client, ws)
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    assert ed.get(f"/w/{ws['slug']}/portals").status_code == 403
    assert ed.post(f"{base}/people", data={"email": "a@b.example"}).status_code == 403
    stranger = new_client()
    assert stranger.get(base).status_code == 404


def test_sign_in_link_by_email(app, client, study, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "base_url", "http://testserver")
    monkeypatch.setattr(s, "mail_backend", "memory")
    mail.outbox.clear()
    base = _portal(client, study["ws"])
    _invite(client, base)
    assert "/portal/signin/" in mail.outbox[-1].body
    anon = TestClient(app, headers=ORIGIN)
    r = anon.post("/portal/login", data={"email": "dana@northwind.example"})
    assert r.status_code == 200 and "If that address is invited" in r.text
    link = re.search(r"http://testserver(/portal/signin/[\w-]+)", mail.outbox[-1].body).group(1)
    assert anon.post(link, follow_redirects=False).status_code == 303
    n = len(mail.outbox)
    assert "If that address is invited" in anon.post("/portal/login", data={"email": "nobody@x.example"}).text
    assert len(mail.outbox) == n
    mail.outbox.clear()


def test_business_only(app, client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    r = client.post(f"/w/{ws['slug']}/portals", data={"name": "Northwind"}, follow_redirects=False)
    assert "/portals?" in r.headers["location"]
    later = datetime.now(timezone.utc) + timedelta(seconds=2)
    put_on_plan(client, ws["id"], plan="business", sid=sid, modified=later)
    assert "/portals/" in client.post(f"/w/{ws['slug']}/portals", data={"name": "Northwind"},
                                      follow_redirects=False).headers["location"]
    assert main_user_id()

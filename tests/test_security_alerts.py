"""Security alerts to owners (app/security_alerts.py, master plan step 79).

Each alert fires once at its threshold and not below; account events reach the owners of every workspace the person
is in; owners only reach the page; a plan without the feature raises nothing.
"""
import uuid

from sqlalchemy import select

from app import audit
from app.db import SessionLocal
from app.models import AuditEvent, SecurityAlert, User
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_comments import person
from tests.test_email import mail_on  # noqa: F401


def alerts(ws, kind=None):
    with SessionLocal() as db:
        q = select(SecurityAlert).where(SecurityAlert.workspace_id == uuid.UUID(ws["id"]))
        if kind:
            q = q.where(SecurityAlert.kind == kind)
        return db.scalars(q).all()


def limits(client, ws, **kw):
    form = {"turned_on": "on", "view_limit": "5", "view_minutes": "60", "export_limit": "2", "export_hours": "24",
            "domains": "", **kw}
    r = client.post(f"/w/{ws['slug']}/security-alerts", data=form, follow_redirects=False)
    assert r.status_code == 303, r.text


def interview(client, pid, n):
    r = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": f"Call {n}", "body": f"Ana: interview number {n}.", "allow_duplicate": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def account_event(email, action, **details):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        audit.record(db, action, actor=u, target=u.email, **details)
        db.commit()


def test_many_views_fires_once_at_the_threshold(client, new_client, mail_on):
    ws = new_ws(client)
    limits(client, ws)
    pid = make_project_in(client, ws)
    tids = [interview(client, pid, n) for n in range(7)]
    reader = person(new_client, ws, "editor", "Reader")
    for tid in tids[:4]:
        assert reader.get(f"/api/v1/projects/{pid}/transcripts/{tid}").status_code == 200
    assert alerts(ws) == []
    mail_on.clear()
    assert reader.get(f"/api/v1/projects/{pid}/transcripts/{tids[4]}").status_code == 200
    got = alerts(ws, "many_views")
    assert len(got) == 1 and got[0].person_email == reader.email and got[0].details["count"] == 5
    assert [m.subject for m in mail_on if "Security alert" in m.subject] == [
        f"Security alert in {ws['name']}: Many interviews opened"]
    for tid in tids[5:]:  # above the threshold, inside the window: no second alert
        reader.get(f"/api/v1/projects/{pid}/transcripts/{tid}")
    assert len(alerts(ws, "many_views")) == 1
    inbox = client.get("/inbox").text
    assert f"Security alert: {reader.email} opened 5 interviews in 60 minutes" in inbox
    assert "Security alert" not in reader.get("/inbox").text  # only owners hear about it


def make_project_in(client, ws):
    r = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Study"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_many_exports(client):
    ws = new_ws(client)
    limits(client, ws, export_limit="3")
    for _ in range(2):
        assert client.get(f"/api/v1/workspaces/{ws['id']}/export").status_code == 200
    assert alerts(ws) == []
    client.get(f"/api/v1/workspaces/{ws['id']}/export")
    client.get(f"/api/v1/workspaces/{ws['id']}/export")
    assert len(alerts(ws, "many_exports")) == 1


def test_account_events_reach_every_workspace_of_the_person(client, new_client):
    ws1, ws2, other = new_ws(client), new_ws(client), new_ws(client)
    p = person(new_client, ws1, "editor", "Tok")
    person_join(ws2, p.email)
    r = p.post("/account/tokens", data={"name": "laptop", "scope": "write"}, follow_redirects=False)
    assert r.status_code == 303
    for ws in (ws1, ws2):
        (a,) = alerts(ws, "new_token")
        assert a.details["scope"] == "write"
    assert alerts(other) == []
    account_event(p.email, "account.2fa_disabled")
    assert len(alerts(ws1, "two_factor_off")) == 1


def person_join(ws, email):
    from tests.test_comments import join
    join(ws["id"], email, "viewer")


def test_new_device_only_after_a_known_one(client, new_client):
    ws = new_ws(client)
    p = person(new_client, ws, "editor", "Dev")
    # The sign-in in new_client came from the test client's device; signing in again from it is not new.
    account_event(p.email, "login.success", device="testclient")
    assert alerts(ws, "new_device") == []
    account_event(p.email, "login.success", device="Firefox on Linux")
    (a,) = alerts(ws, "new_device")
    assert "Firefox on Linux" in client.get(f"/w/{ws['slug']}/security-alerts").text
    account_event(p.email, "login.success", device="Firefox on Linux")
    assert len(alerts(ws, "new_device")) == 1


def test_member_from_outside_the_expected_domains(client, new_client):
    ws = new_ws(client)
    limits(client, ws, domains="example.org")
    person(new_client, ws, "viewer", "Outsider")  # join() adds directly; the log entry is what alerts read
    with SessionLocal() as db:
        audit.record(db, "member.added", workspace_id=uuid.UUID(ws["id"]), target="ana@example.com", role="viewer")
        audit.record(db, "member.added", workspace_id=uuid.UUID(ws["id"]), target="bo@example.org", role="viewer")
        db.commit()
    (a,) = alerts(ws, "outside_domain")
    assert a.person_email == "ana@example.com" and a.details["domain"] == "example.com"


def test_turned_off_and_limits_checked(client):
    ws = new_ws(client)
    r = client.post(f"/w/{ws['slug']}/security-alerts", data={"view_limit": "1", "view_minutes": "60",
                                                               "export_limit": "2", "export_hours": "24"})
    assert r.status_code == 400
    limits(client, ws, turned_on="", export_limit="1")
    client.get(f"/api/v1/workspaces/{ws['id']}/export")
    assert alerts(ws) == []
    with SessionLocal() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "security_alerts.changed",
                                                  AuditEvent.workspace_id == uuid.UUID(ws["id"]))) is not None


def test_owners_only(client, new_client):
    ws = new_ws(client)
    ed = person(new_client, ws, "editor", "Ed")
    assert ed.get(f"/w/{ws['slug']}/security-alerts").status_code == 403
    assert new_client().get(f"/w/{ws['slug']}/security-alerts").status_code == 404


def test_business_plan_only(client, hosted):
    team, biz = new_ws(client), new_ws(client)
    put_on_plan(client, team["id"], "team")
    put_on_plan(client, biz["id"], "business")
    r = client.post(f"/w/{team['slug']}/security-alerts",
                    data={"turned_on": "on", "view_limit": "5", "view_minutes": "60", "export_limit": "1",
                          "export_hours": "24"}, follow_redirects=False)
    assert r.status_code in (303, 402)
    limits(client, biz, export_limit="1")
    for ws in (team, biz):
        client.get(f"/api/v1/workspaces/{ws['id']}/export")
    assert alerts(team) == [] and len(alerts(biz, "many_exports")) == 1

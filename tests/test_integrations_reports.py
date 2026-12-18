"""Scheduled reports (app/integrations/report_schedule.py, master plan step 71b).

An owner schedules a report weekly or monthly; the email holds links to it, its PDF and its Markdown, never its
text; a private project's report goes only to its people; each email's stop link takes that person off the schedule."""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app.db import SessionLocal
from app.integrations import report_schedule
from app.models import AuditEvent, Project, ReportSchedule
from tests.conftest import MAIN_EMAIL
from tests.helpers import make_project
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_email import mail_on  # noqa: F401
from tests.test_report_collab import _report


@pytest.fixture(autouse=True)
def only_this_tests_schedules():
    with SessionLocal() as db:
        db.execute(text("DELETE FROM report_schedules"))
        db.commit()


def _schedule(client, ws, rid, every="week", audience="everyone"):
    return client.post(f"/w/{ws['slug']}/integrations/reports",
                       data={"report_id": rid, "every": every, "audience": audience}, follow_redirects=False)


def _due(rid):
    with SessionLocal() as db:
        db.execute(update(ReportSchedule).where(ReportSchedule.report_id == uuid.UUID(rid))
                   .values(next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()


def _mine(outbox, email, title):
    return [m for m in outbox if m.to == email and m.subject == f"Report: {title}"]


def test_owner_schedules_a_report_and_members_get_links(client, new_client, mail_on):  # noqa: F811
    ws, proj = make_project(client, "Report study")
    rid = _report(client, proj["id"], "Weekly readout")
    ed = new_client()
    add_member(client, ws, ed.email, "editor")
    page = client.get(f"/w/{ws['slug']}/integrations")
    assert "Scheduled reports" in page.text and "Weekly readout" in page.text
    assert _schedule(client, ws, rid).status_code == 303
    assert "Weekly readout" in client.get(f"/w/{ws['slug']}/integrations").text
    assert report_schedule.run() == 0  # not due yet: the first goes out at the next 03:00 UTC
    _due(rid)
    assert report_schedule.run() == 1
    assert report_schedule.run() == 0  # the next one is a week on
    [m] = _mine(mail_on, ed.email, "Weekly readout")
    assert f"/p/{proj['id']}/r/{rid}/pdf" in m.body and f"/p/{proj['id']}/r/{rid}/md" in m.body
    assert _mine(mail_on, MAIN_EMAIL, "Weekly readout")
    with SessionLocal() as db:
        kinds = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"integration.report_scheduled", "integration.report_sent"} <= kinds

    # owners only: the editor got the email but can't see the schedules
    assert _mine(mail_on, ed.email, "Weekly readout") and ed.get(f"/w/{ws['slug']}/integrations").status_code == 403
    assert _schedule(ed, ws, rid).status_code == 403

    # the audience "owners" leaves the editor out
    assert _schedule(client, ws, rid, audience="owners").status_code == 303
    _due(rid)
    assert report_schedule.run() == 1
    assert len(_mine(mail_on, ed.email, "Weekly readout")) == 1

    # removing it stops the emails
    assert client.post(f"/w/{ws['slug']}/integrations/reports/{rid}/off", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(ReportSchedule, uuid.UUID(rid)) is None


def test_private_projects_and_the_stop_link(app, client, new_client, mail_on):  # noqa: F811
    ws, proj = make_project(client, "Private report")
    rid = _report(client, proj["id"], "Secret readout")
    ed = new_client()
    add_member(client, ws, ed.email, "editor")
    with SessionLocal() as db:
        db.get(Project, uuid.UUID(proj["id"])).private = True
        db.commit()
    _schedule(client, ws, rid)
    _due(rid)
    report_schedule.run()
    assert _mine(mail_on, ed.email, "Secret readout") == []  # not one of the private project's people
    [m] = _mine(mail_on, MAIN_EMAIL, "Secret readout")
    path = re.search(r"http://testserver(/email/stop/[\w.-]+)", m.body).group(1)
    anon = TestClient(app, headers={"origin": "http://testserver"})
    assert "Secret readout" in anon.get(path).text
    assert anon.post(path).status_code == 200
    _due(rid)
    report_schedule.run()
    assert len(_mine(mail_on, MAIN_EMAIL, "Secret readout")) == 1


def test_a_report_from_another_workspace_is_not_found(client):
    ws, _ = make_project(client, "Mine")
    _, other = make_project(client, "Other")
    rid = _report(client, other["id"], "Not yours")
    assert _schedule(client, ws, rid).status_code == 404
    assert _schedule(client, ws, rid, every="daily").status_code == 404


def test_the_plan_gate(client, hosted, mail_on):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P"}).json()
    rid = _report(client, proj["id"], "Gated readout")
    assert "Not%20saved" in _schedule(client, ws, rid).headers["location"]
    put_on_plan(client, ws["id"], plan="team", sid=sid)
    assert _schedule(client, ws, rid).status_code == 303
    put_on_plan(client, ws["id"], plan="starter", sid=sid, modified=datetime.now(timezone.utc) + timedelta(seconds=5))
    _due(rid)
    assert report_schedule.run() == 0 and _mine(mail_on, MAIN_EMAIL, "Gated readout") == []
    with SessionLocal() as db:
        assert db.get(ReportSchedule, uuid.UUID(rid)).next_run_at > datetime.now(timezone.utc)  # kept, waits
    assert client.post(f"/w/{ws['slug']}/integrations/reports/{rid}/off", follow_redirects=False).status_code == 303

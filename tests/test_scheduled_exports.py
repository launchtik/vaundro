"""Scheduled workspace exports (app/scheduled_exports.py, app/scheduled_exports_web.py), master plan step 67.

Owners pick weekly or monthly; the export is made in the background, kept for download (the newest few), and an
owner who asked gets an email with a link only, never the content. Team and Business on the hosted service."""
import io
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, update

from app import scheduled_exports
from app.db import SessionLocal
from app.models import AuditEvent, ExportSchedule, ScheduledExport
from tests.conftest import MAIN_EMAIL
from tests.helpers import make_project, signed_in_client
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_email import mail_on  # noqa: F401
from tests.test_plan_features import end_plan


@pytest.fixture(autouse=True)
def only_this_tests_schedules():
    """run() looks at every workspace: take other tests' schedules out of its way."""
    with SessionLocal() as db:
        db.execute(text("DELETE FROM export_schedules"))
        db.commit()


def _study(client):
    ws, proj = make_project(client, "Export study")
    client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "Mina", "body": "Setup took weeks."})
    return ws, proj


def _schedule(client, ws, every="week", email_me=""):
    return client.post(f"/w/{ws['slug']}/exports/schedule", data={"every": every, "email_me": email_me},
                       follow_redirects=False)


def _due(ws):
    with SessionLocal() as db:
        db.execute(update(ExportSchedule).where(ExportSchedule.workspace_id == uuid.UUID(ws["id"]))
                   .values(next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()


def _files(ws):
    with SessionLocal() as db:
        return list(db.scalars(select(ScheduledExport).where(ScheduledExport.workspace_id == uuid.UUID(ws["id"]))))


def test_next_run_is_at_night_and_a_week_or_month_on():
    at = datetime(2026, 1, 31, 10, 0, tzinfo=timezone.utc)
    assert scheduled_exports.first_run(at) == datetime(2026, 2, 1, 3, 0, tzinfo=timezone.utc)
    assert scheduled_exports.next_after("week", at).date().isoformat() == "2026-02-07"
    assert scheduled_exports.next_after("month", at).date().isoformat() == "2026-02-28"  # no 31 February


def test_owner_schedules_and_the_export_is_kept_for_download(client, mail_on):  # noqa: F811
    ws, proj = _study(client)
    page = client.get(f"/w/{ws['slug']}/exports")
    assert page.status_code == 200 and "Scheduled exports" in page.text
    assert f"/w/{ws['slug']}/exports" in client.get(f"/w/{ws['slug']}/settings").text
    r = _schedule(client, ws, "week", "1")
    assert r.status_code == 303
    _due(ws)
    assert scheduled_exports.run() == 1
    assert scheduled_exports.run() == 0  # the next one is a week on
    f = _files(ws)[0]
    assert f.transcripts == 1 and f.size_bytes > 0

    mails = [m for m in mail_on if m.to == MAIN_EMAIL]
    assert len(mails) == 1 and f"/w/{ws['slug']}/exports" in mails[0].body
    assert "Setup took weeks" not in mails[0].body and "Mina" not in mails[0].body  # a link, never the content

    d = client.get(f"/w/{ws['slug']}/exports/{f.id}")
    assert d.status_code == 200 and d.headers["content-type"] == "application/zip"
    assert "no-store" in d.headers["cache-control"]
    names = zipfile.ZipFile(io.BytesIO(d.content)).namelist()
    assert names
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
        assert {"workspace.export_scheduled", "workspace.export_scheduled_run",
                "workspace.scheduled_export_downloaded"} <= actions
        assert db.execute(text("SELECT count(*) FROM transcript_views WHERE workspace_id = :w"),
                          {"w": ws["id"]}).scalar() >= 2  # made, and downloaded


def test_only_the_newest_exports_are_kept_and_turning_off_deletes_them(client, monkeypatch):
    monkeypatch.setattr(scheduled_exports, "KEEP", 2)
    ws, proj = _study(client)
    _schedule(client, ws, "month")
    for _ in range(3):
        _due(ws)
        assert scheduled_exports.run() == 1
    assert len(_files(ws)) == 2
    r = _schedule(client, ws, "off")
    assert r.status_code == 303
    assert _files(ws) == []
    with SessionLocal() as db:
        assert db.get(ExportSchedule, uuid.UUID(ws["id"])) is None


def test_only_owners_see_or_download_exports(app, client):
    ws, proj = _study(client)
    _schedule(client, ws, "week")
    _due(ws)
    scheduled_exports.run()
    f = _files(ws)[0]
    editor = signed_in_client(app)
    add_member(client, ws, editor.email, "editor")
    assert editor.get(f"/w/{ws['slug']}/exports").status_code == 403
    assert editor.get(f"/w/{ws['slug']}/exports/{f.id}").status_code == 403
    assert editor.post(f"/w/{ws['slug']}/exports/schedule", data={"every": "off"}).status_code == 403
    assert editor.get(f"/api/v1/workspaces/{ws['id']}/export-schedule").status_code == 403
    other, _ = make_project(client, "Other")
    assert client.get(f"/w/{other['slug']}/exports/{f.id}").status_code == 404  # not that workspace's file


def test_api_sets_the_schedule(client):
    ws, proj = _study(client)
    r = client.put(f"/api/v1/workspaces/{ws['id']}/export-schedule", json={"every": "month"})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/v1/workspaces/{ws['id']}/export-schedule").json()
    assert got["every"] == "month" and got["next_run_at"]
    assert client.put(f"/api/v1/workspaces/{ws['id']}/export-schedule", json={"every": "daily"}).status_code == 422
    _due(ws)
    scheduled_exports.run()
    f = client.get(f"/api/v1/workspaces/{ws['id']}/export-schedule").json()["exports"][0]
    d = client.get(f"/api/v1/workspaces/{ws['id']}/scheduled-exports/{f['id']}")
    assert d.status_code == 200 and d.headers["content-type"] == "application/zip"


def test_a_failed_export_is_tried_again_and_says_so(client, monkeypatch):
    ws, proj = _study(client)
    _schedule(client, ws, "week")
    _due(ws)
    from app import export

    def broken(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(export, "build_export", broken)
    assert scheduled_exports.run() == 0
    with SessionLocal() as db:
        s = db.get(ExportSchedule, uuid.UUID(ws["id"]))
        assert s.last_error and s.next_run_at < datetime.now(timezone.utc) + timedelta(hours=7)
    assert "It will be tried again" in client.get(f"/w/{ws['slug']}/exports").text


def test_starter_plan_cannot_schedule_and_a_lapsed_plan_pauses_runs(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    page = client.get(f"/w/{ws['slug']}/exports")
    assert page.status_code == 200 and "Team plan" in page.text
    r = _schedule(client, ws, "week")
    assert r.status_code in (303, 402)
    with SessionLocal() as db:
        assert db.get(ExportSchedule, uuid.UUID(ws["id"])) is None
    end_plan(client, ws["id"], sid, "starter")

    ws2 = new_ws(client)
    sid2 = put_on_plan(client, ws2["id"], plan="team")
    assert _schedule(client, ws2, "week").status_code == 303
    end_plan(client, ws2["id"], sid2, "team")
    _due(ws2)
    assert scheduled_exports.run() == 0
    with SessionLocal() as db:
        assert db.get(ExportSchedule, uuid.UUID(ws2["id"])) is not None  # kept, for when the plan comes back
    assert _files(ws2) == []


def test_stop_link_in_the_email_turns_the_email_off(client, mail_on):  # noqa: F811
    import re
    ws, proj = _study(client)
    _schedule(client, ws, "week", "1")
    _due(ws)
    scheduled_exports.run()
    m = [m for m in mail_on if m.to == MAIN_EMAIL][0]
    path = re.search(r"http://testserver(/email/stop/[\w.-]+)", m.body).group(1)
    client.post(path)
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM export_emails WHERE workspace_id = :w"),
                          {"w": ws["id"]}).scalar() == 0

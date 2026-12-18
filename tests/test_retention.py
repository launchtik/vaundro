"""Retention rules (app/retention.py, app/retention_web.py), master plan step 75.

Owners set a period and an action per workspace. Archive makes old interviews read-only and hides them from lists
and search; delete warns the owners a week ahead, then puts them in the recycle bin. The preview is what runs, a
run is safe to repeat, private projects are covered, and nothing happens once the plan stops including it."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, update

from app import retention
from app.db import SessionLocal
from app.models import AuditEvent, BinItem, RetentionNotice, RetentionRule, Transcript, Workspace
from tests.conftest import MAIN_EMAIL
from tests.helpers import make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_email import mail_on  # noqa: F401
from tests.test_plan_features import end_plan

OLD, NEW = "2020-01-15", date.today().isoformat()


@pytest.fixture(autouse=True)
def only_this_tests_rules(client):
    """run() looks at every workspace: take other tests' rules out of its way."""
    with SessionLocal() as db:
        db.execute(text("DELETE FROM retention_rules"))
        db.commit()


def _interview(client, proj, title, day):
    r = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": title, "body": f"{title} said setup took weeks.", "interview_date": day})
    assert r.status_code == 201, r.text
    return r.json()


def _study(client):
    ws, proj = make_project(client, "Retention study")
    old, new = _interview(client, proj, "Mina", OLD), _interview(client, proj, "Joon", NEW)
    return ws, proj, old, new


def _set(client, ws, action, months=12):
    return client.post(f"/w/{ws['slug']}/retention", data={"action": action, "months": str(months)},
                       follow_redirects=False)


def _plan(ws, at=None):
    with SessionLocal() as db:
        w = db.get(Workspace, uuid.UUID(ws["id"]))
        p = retention.plan(db, w, db.get(RetentionRule, w.id), at)
        return {t.id for t in p.now}, {t.id for t in p.warn}


def _exists(tid):
    with SessionLocal() as db:
        return db.get(Transcript, uuid.UUID(tid))


def test_months_before_keeps_to_the_month():
    assert retention.months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert retention.months_before(date(2026, 1, 15), 13) == date(2024, 12, 15)


def test_off_by_default_and_owner_only(client):
    ws, proj, old, _ = _study(client)
    assert retention.run() == 0
    assert _exists(old["id"]).archived_at is None
    page = client.get(f"/w/{ws['slug']}/retention")
    assert page.status_code == 200 and "Retention rules" in page.text
    assert f"/w/{ws['slug']}/retention" in client.get(f"/w/{ws['slug']}/settings").text


def test_archive_hides_old_interviews_and_makes_them_read_only(client):
    ws, proj, old, new = _study(client)
    hl = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                     json={"transcript_id": old["id"], "start_offset": 0, "end_offset": 4})
    assert hl.status_code == 201, hl.text
    assert _set(client, ws, "archive").status_code == 303
    preview = client.get(f"/w/{ws['slug']}/retention").text
    assert "Archives 1 interview" in preview and "Mina" in preview and "Joon" not in preview
    planned, _ = _plan(ws)
    assert planned == {uuid.UUID(old["id"])}

    assert retention.run() == 1
    assert _exists(old["id"]).archived_at is not None and _exists(new["id"]).archived_at is None
    assert retention.run() == 0  # once a day
    assert _plan(ws)[0] == set()  # and nothing left to do

    listed = [t["title"] for t in client.get(f"/api/v1/projects/{proj['id']}/transcripts").json()]
    assert listed == ["Joon"]
    assert [t["title"] for t in client.get(f"/api/v1/projects/{proj['id']}/transcripts?archived=true").json()] == ["Mina"]
    page = client.get(f"/p/{proj['id']}").text
    assert "1 archived interview" in page
    hits = client.get(f"/api/v1/projects/{proj['id']}/search", params={"q": "setup"}).json()
    assert {h["transcript_id"] for h in hits} == {new["id"]}
    page = client.get(f"/w/{ws['slug']}/search", params={"q": "setup"}).text
    assert "Joon said" in page and "Mina said" not in page
    # read-only, but it still opens
    assert client.get(f"/p/{proj['id']}/t/{old['id']}").status_code == 200
    r = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": old["id"], "start_offset": 5, "end_offset": 9})
    assert r.status_code == 409

    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"workspace.retention_set", "retention.run", "retention.archived"} <= actions

    # turning the rule off brings it back
    assert _set(client, ws, "off").status_code == 303
    assert _exists(old["id"]).archived_at is None


def test_delete_warns_a_week_ahead_then_bins(client, mail_on):  # noqa: F811
    ws, proj, old, new = _study(client)
    assert _set(client, ws, "delete").status_code == 303
    planned, warn = _plan(ws)
    assert planned == set() and warn == {uuid.UUID(old["id"])}
    assert retention.run() == 1
    mails = [m for m in mail_on if m.to == MAIN_EMAIL]
    assert len(mails) == 1 and f"/w/{ws['slug']}/retention" in mails[0].body
    assert "Mina" not in mails[0].body and "setup" not in mails[0].body  # counts and a link only
    assert _exists(old["id"]) is not None  # nothing deleted yet

    # six days on: still waiting; seven: what the preview says is what runs
    six = datetime.now(timezone.utc) + timedelta(days=6)
    assert _plan(ws, six) == (set(), set())
    later = datetime.now(timezone.utc) + timedelta(days=8)
    planned, warn = _plan(ws, later)
    assert planned == {uuid.UUID(old["id"])} and warn == set()
    assert retention.run(later) == 1
    assert _exists(old["id"]) is None and _exists(new["id"]) is not None
    with SessionLocal() as db:
        assert db.scalar(select(BinItem.id).where(BinItem.workspace_id == uuid.UUID(ws["id"]))) is not None
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.action == "retention.deleted",
                                                     AuditEvent.target == "Mina")) is not None
    # running again the same day, or the same plan again, changes nothing
    assert retention.run(later) == 0
    assert _plan(ws, later) == (set(), set())


def test_changing_the_rule_drops_warnings(client):
    ws, proj, old, _ = _study(client)
    _set(client, ws, "delete")
    retention.run()
    _set(client, ws, "delete", months=24)
    with SessionLocal() as db:
        assert db.scalar(select(RetentionNotice.transcript_id).where(
            RetentionNotice.workspace_id == uuid.UUID(ws["id"]))) is None
    later = datetime.now(timezone.utc) + timedelta(days=8)
    assert _plan(ws, later)[0] == set()  # warned again first, never deleted on an old warning


def test_private_projects_are_covered(client):
    ws, proj, old, _ = _study(client)
    assert client.post(f"/p/{proj['id']}/private", follow_redirects=False).status_code in (303, 200)
    _set(client, ws, "archive")
    assert retention.run() == 1
    assert _exists(old["id"]).archived_at is not None


def test_bad_values_are_refused(client):
    ws, *_ = _study(client)
    assert _set(client, ws, "shred").status_code == 422
    assert _set(client, ws, "delete", months=0).status_code == 422
    with SessionLocal() as db:
        assert db.get(RetentionRule, uuid.UUID(ws["id"])) is None


def test_nothing_runs_after_the_plan_stops_including_it(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    assert "Business plan" in client.get(f"/w/{ws['slug']}/retention").text
    assert _set(client, ws, "delete").status_code in (303, 402)
    with SessionLocal() as db:
        assert db.get(RetentionRule, uuid.UUID(ws["id"])) is None
    end_plan(client, ws["id"], sid, "team")

    ws2 = new_ws(client)
    sid2 = put_on_plan(client, ws2["id"], plan="business")
    proj = client.post(f"/api/v1/workspaces/{ws2['id']}/projects", json={"name": "Old"}).json()
    old = _interview(client, proj, "Mina", OLD)
    assert _set(client, ws2, "delete").status_code == 303
    assert retention.run() == 1  # warned
    end_plan(client, ws2["id"], sid2, "business")
    later = datetime.now(timezone.utc) + timedelta(days=8)
    assert retention.run(later) == 1
    assert _exists(old["id"]) is not None  # nothing deleted
    with SessionLocal() as db:
        r = db.get(RetentionRule, uuid.UUID(ws2["id"]))
        assert r is not None and "doesn't include" in r.last_error  # kept for when the plan comes back
        assert db.scalar(select(RetentionNotice.transcript_id).where(
            RetentionNotice.workspace_id == uuid.UUID(ws2["id"]))) is None  # warned again before any delete

"""Transcription hours per hosted plan (app/billing/usage.py): 10, 40 and 150 hours a month, 2 in the trial.

Self-hosted servers (HOSTED off) have no limit; finished transcriptions are still counted, by length only.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app import billing
from app.billing import usage
from app.config import get_settings
from app.db import SessionLocal
from app.models import BillingSubscription, TranscriptionJob, TranscriptionUsage
from app.transcription import engine, jobs
from tests.helpers import make_project
from tests.test_billing import hosted, main_user_id, new_ws, put_on_plan, send_webhook, sub_event  # noqa: F401
from tests.test_plan_features import end_plan
from tests.test_transcription import FakeTranscriber, _upload, _worker

HOUR = 3600.0


@pytest.fixture(autouse=True)
def empty_queue(app):
    with SessionLocal() as db:
        db.execute(text("DELETE FROM transcription_jobs"))
        db.commit()


class Audio:
    """Stands in for decoded audio: only its length (samples at 16 kHz) is read before transcribing."""
    def __init__(self, seconds):
        self.n = int(seconds * engine.SAMPLE_RATE)

    def __len__(self):
        return self.n


@pytest.fixture
def tx(monkeypatch):
    monkeypatch.setattr(get_settings(), "transcribe", "worker")
    length = {"s": 60.0}
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: Audio(length["s"]))
    return length


def sub_row(polar_id):
    with SessionLocal() as db:
        return db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == polar_id))


def add_usage(ws_id, seconds, sub_id=None, when=None):
    with SessionLocal() as db:
        row = TranscriptionUsage(workspace_id=ws_id, billing_subscription_id=sub_id, seconds=seconds)
        if when:
            row.recorded_at = when
        db.add(row)
        db.commit()


def usage_rows(ws_id):
    with SessionLocal() as db:
        return list(db.scalars(select(TranscriptionUsage).where(TranscriptionUsage.workspace_id == ws_id)))


def planned_project(client, plan="starter", **kw):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan=plan, **kw)
    r = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Calls"})
    assert r.status_code == 201, r.text
    return ws, r.json(), sid


def run_job():
    fake = FakeTranscriber()
    assert _worker(fake).run_once() is True
    with SessionLocal() as db:
        return db.scalar(select(TranscriptionJob).order_by(TranscriptionJob.created_at.desc()))


# --- the month and the wording -------------------------------------------------------------------

def test_plan_month_follows_the_billing_period():
    utc = timezone.utc
    sub = BillingSubscription(current_period_start=datetime(2027, 1, 31, 9, tzinfo=utc))
    assert usage.month_of(sub, datetime(2027, 3, 1, tzinfo=utc)) == (
        datetime(2027, 2, 28, 9, tzinfo=utc), datetime(2027, 3, 31, 9, tzinfo=utc))
    # yearly plans: the period is a year, the hours still reset monthly on the same day
    sub = BillingSubscription(current_period_start=datetime(2026, 12, 3, tzinfo=utc))
    assert usage.month_of(sub, datetime(2027, 2, 10, tzinfo=utc)) == (
        datetime(2027, 2, 3, tzinfo=utc), datetime(2027, 3, 3, tzinfo=utc))
    # the day it starts belongs to the new month
    assert usage.month_of(sub, datetime(2027, 2, 3, tzinfo=utc))[0] == datetime(2027, 2, 3, tzinfo=utc)
    # no start from Polar yet: counts from when the subscription was first seen
    sub = BillingSubscription(created_at=datetime(2026, 12, 16, tzinfo=utc))
    assert usage.month_of(sub, datetime(2026, 12, 20, tzinfo=utc))[0] == datetime(2026, 12, 16, tzinfo=utc)


def test_wording():
    assert usage.fmt_hours(0) == "0" and usage.fmt_hours(60) == "0.1" and usage.fmt_hours(6.2 * HOUR) == "6.2"
    assert usage.fmt_hours(10 * HOUR) == "10"
    assert usage.fmt_length(43 * 60) == "43 min" and usage.fmt_length(65 * 60) == "1 h 5 min"
    assert usage.fmt_length(2 * HOUR) == "2 h"
    a = usage.Allowance(10 * HOUR, 6.2 * HOUR, resets=datetime(2027, 1, 3, tzinfo=timezone.utc))
    assert a.summary == "6.2 of 10 hours used this month. They reset on 3 January 2027."
    assert a.percent == 62 and a.left_s == pytest.approx(3.8 * HOUR)
    assert usage.Allowance(2 * HOUR, 0, trial=True).summary == "0 of 2 hours used in the free trial."


# --- self-hosted ---------------------------------------------------------------------------------

def test_self_hosted_has_no_limit_but_counts_lengths(client, tx):
    ws, proj = make_project(client)
    add_usage(ws["id"], 1000 * HOUR)  # far past any plan
    tx["s"] = 3 * HOUR
    assert _upload(client, proj["id"]).status_code == 303
    page = client.get(f"/p/{proj['id']}").text
    assert "hours used" not in page
    job = run_job()
    assert job.status == "done"
    rows = usage_rows(ws["id"])
    assert sorted(r.seconds for r in rows) == [12.0, 1000 * HOUR]  # the fake transcriber's 12 s
    assert all(r.billing_subscription_id is None for r in rows)


# --- hosted plans --------------------------------------------------------------------------------

def test_hours_left_show_and_a_recording_that_fits_is_counted(client, hosted, tx):
    ws, proj, sid = planned_project(client, "starter")
    sub = sub_row(sid)
    add_usage(ws["id"], 6 * HOUR, sub.id)
    page = client.get(f"/p/{proj['id']}").text
    assert "6 of 10 hours used this month" in page and 'class="hours"' in page
    assert "6 of 10 hours used this month" in client.get(f"/w/{ws['slug']}/billing").text

    assert _upload(client, proj["id"]).status_code == 303
    job = run_job()
    assert job.status == "done"
    counted = [r for r in usage_rows(ws["id"]) if r.job_id == job.id]
    assert len(counted) == 1 and counted[0].seconds == 12.0 and counted[0].billing_subscription_id == sub.id


def audio_rows(job_id):
    with SessionLocal() as db:
        return db.scalar(text("SELECT count(*) FROM transcription_audio WHERE job_id = :j"), {"j": job_id})


def test_a_recording_longer_than_whats_left_waits_and_is_kept(client, hosted, tx):
    ws, proj, sid = planned_project(client, "starter")
    add_usage(ws["id"], 9.5 * HOUR, sub_row(sid).id)
    tx["s"] = 2 * HOUR
    assert _upload(client, proj["id"]).status_code == 303  # its length isn't known until the worker reads it
    fake = FakeTranscriber()
    assert _worker(fake).run_once() is True
    assert fake.calls == []  # never transcribed
    with SessionLocal() as db:
        job = db.scalar(select(TranscriptionJob).where(TranscriptionJob.project_id == proj["id"]))
    assert job.status == "held" and job.duration_s == 2 * HOUR
    assert job.attempts == 0  # waiting isn't a try: a restart after it is released mustn't count as the second
    assert job.error.startswith("Waiting: the recording is 2 h long, and this workspace has 30 min of "
                                "transcription left this month. They reset on ")
    assert job.error.endswith("The recording is kept until then.")
    assert audio_rows(job.id) > 0  # the recording is kept, not deleted
    assert len(usage_rows(ws["id"])) == 1  # a waiting recording uses nothing
    page = client.get(f"/p/{proj['id']}").text
    assert "Waiting: the recording is 2 h long" in page and "Delete this waiting recording?" in page

    # still too long: a worker's periodic check leaves it waiting
    with SessionLocal() as db:
        assert jobs.release_held(db) == 0
        db.commit()

    # a recording that fits, with a minute to spare for rounding, goes through meanwhile
    tx["s"] = 30 * 60 + 50
    _upload(client, proj["id"])
    assert run_job().status == "done"

    # a bigger plan: the waiting recording goes back in the queue by itself and is transcribed
    send_webhook(client, sub_event(proj["workspace_id"], sid=sid, plan="team", user_id=main_user_id(),
                                   modified=datetime.now(timezone.utc) + timedelta(seconds=5)))
    with SessionLocal() as db:
        assert jobs.release_held(db) == 1
        db.commit()
    tx["s"] = 2 * HOUR
    with SessionLocal() as db:
        assert db.get(TranscriptionJob, job.id).status == "queued"
    fake = FakeTranscriber()
    assert _worker(fake).run_once() is True
    with SessionLocal() as db:
        assert db.get(TranscriptionJob, job.id).status == "done"
    assert audio_rows(job.id) == 0
    end_plan(client, proj["workspace_id"], sid, "team")


def test_a_recording_waits_while_the_plan_has_ended(client, hosted, tx):
    ws, proj, sid = planned_project(client, "starter")
    assert _upload(client, proj["id"]).status_code == 303
    end_plan(client, ws["id"], sid, "starter")  # the plan ends before the worker gets to it
    fake = FakeTranscriber()
    assert _worker(fake).run_once() is True
    assert fake.calls == []
    with SessionLocal() as db:
        job = db.scalar(select(TranscriptionJob).where(TranscriptionJob.project_id == proj["id"]))
    assert job.status == "held" and "read-only because of its plan" in job.error and audio_rows(job.id) > 0
    # the queue's periodic check leaves it alone while there's no plan
    w = _worker(FakeTranscriber())
    assert w.run_once() is False
    with SessionLocal() as db:
        assert db.get(TranscriptionJob, job.id).status == "held"
    # an editor can still delete it while the workspace is read-only
    r = client.post(f"/p/{proj['id']}/recordings/{job.id}/remove", follow_redirects=False)
    assert r.status_code == 303 and "Deleted%20the%20waiting%20recording" in r.headers["location"]
    with SessionLocal() as db:
        assert db.get(TranscriptionJob, job.id) is None
    assert audio_rows(job.id) == 0


def test_a_waiting_recording_is_queued_again_when_a_plan_returns(client, hosted, tx):
    ws, proj, sid = planned_project(client, "starter")
    assert _upload(client, proj["id"]).status_code == 303
    end_plan(client, ws["id"], sid, "starter")
    _worker(FakeTranscriber()).run_once()
    sid2 = put_on_plan(client, ws["id"], plan="starter")
    fake = FakeTranscriber()
    w = _worker(fake)
    assert w.run_once() is True  # the first pass releases it, then takes it
    with SessionLocal() as db:
        job = db.scalar(select(TranscriptionJob).where(TranscriptionJob.project_id == proj["id"]))
    assert job.status == "done" and len(fake.calls) == 1
    end_plan(client, ws["id"], sid2, "starter")


def test_uploads_are_refused_once_the_hours_are_used(client, hosted, tx):
    ws, proj, sid = planned_project(client, "starter")
    add_usage(ws["id"], 10 * HOUR - 30, sub_row(sid).id)
    page = client.get(f"/p/{proj['id']}").text
    assert "no transcription time left this month" in page
    r = _upload(client, proj["id"])
    assert r.status_code == 303
    flash = client.get(r.headers["location"]).text
    assert "This workspace has used all 10 hours of transcription this month. They reset on" in flash
    assert ".." not in flash
    r = client.post(f"/api/v1/projects/{proj['id']}/recordings", files={"file": ("a.mp3", b"x" * 10)})
    assert r.status_code == 402 and "used all 10 hours" in r.json()["detail"]
    with SessionLocal() as db:
        assert db.scalar(select(TranscriptionJob).where(TranscriptionJob.project_id == proj["id"])) is None


def test_last_months_hours_dont_count(client, hosted, tx):
    start = datetime.now(timezone.utc) - timedelta(days=3)
    ws, proj, sid = planned_project(client, "starter", period_start=start)
    sub = sub_row(sid)
    assert sub.current_period_start == start  # from Polar's webhook
    add_usage(ws["id"], 9 * HOUR, sub.id, when=start - timedelta(days=1))
    add_usage(ws["id"], 1 * HOUR, sub.id, when=start + timedelta(hours=1))
    assert "1 of 10 hours used this month" in client.get(f"/p/{proj['id']}").text


def test_hours_stay_used_when_the_project_is_deleted(client, hosted, tx):
    ws, proj, sid = planned_project(client, "starter")
    _upload(client, proj["id"])
    assert run_job().status == "done"
    assert client.delete(f"/api/v1/projects/{proj['id']}").status_code in (200, 204)
    rows = usage_rows(ws["id"])
    assert len(rows) == 1 and rows[0].billing_subscription_id == sub_row(sid).id


def test_business_workspaces_share_their_hours(client, hosted, tx):
    ws1, proj1, sid = planned_project(client, "business")
    ws2 = new_ws(client)
    ev = sub_event(ws2["id"], sid=sid, plan="business", user_id=main_user_id(),
                   modified=datetime.now(timezone.utc) + timedelta(seconds=1))
    assert send_webhook(client, ev).status_code == 202
    try:
        proj2 = client.post(f"/api/v1/workspaces/{ws2['id']}/projects", json={"name": "p"}).json()
        add_usage(ws1["id"], 100 * HOUR, sub_row(sid).id)
        add_usage(ws2["id"], 20 * HOUR, sub_row(sid).id)
        page = client.get(f"/p/{proj2['id']}").text
        assert "120 of 150 hours used this month" in page
        assert "shared by the plan" in client.get(f"/w/{ws2['slug']}/billing").text
    finally:
        end_plan(client, ws1["id"], sid, "business")


def test_trial_has_two_hours(client, hosted, tx, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "p"}).json()
    page = client.get(f"/p/{proj['id']}").text
    assert "0 of 2 hours used in the free trial" in page
    tx["s"] = 3 * HOUR
    _upload(client, proj["id"])
    job = run_job()
    assert job.status == "held"
    assert "the recording is 3 h long, and this workspace has 2 h of transcription left in the free trial." in job.error
    assert "An owner can pick a plan under Billing to get more." in job.error

    tx["s"] = 60
    _upload(client, proj["id"])
    assert run_job().status == "done"
    rows = usage_rows(ws["id"])
    assert len(rows) == 1 and rows[0].billing_subscription_id is None
    # once it has a plan, the trial's use doesn't count against the plan's month
    put_on_plan(client, ws["id"], plan="starter")
    assert "0 of 10 hours used this month" in client.get(f"/p/{proj['id']}").text


def test_demo_has_no_limit(client, monkeypatch, tx):
    ws, proj = make_project(client)
    monkeypatch.setattr(get_settings(), "hosted", True)
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    assert not billing.enabled()
    with SessionLocal() as db:
        from app.models import Workspace
        assert usage.allowance(db, db.get(Workspace, ws["id"])) is None

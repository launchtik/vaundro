"""Automatic ops responses (app/ops_responses.py, master plan step 31): alerts for recordings that failed after a
retry, a stuck queue, email failures and bounces, cost spikes, and Resend's webhook. Mail goes to the outbox."""
import base64
import hashlib
import hmac
import json
import time
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from app import alerts, mail, ops_responses
from app.config import get_settings
from app.db import SessionLocal
from tests.helpers import make_project


@pytest.fixture
def on(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "mail_backend", "memory")
    monkeypatch.setattr(s, "alert_email", "ops@example.com")
    with SessionLocal() as db:
        for t in ("alert_state", "backup_runs", "mail_counts", "transcription_usage", "support_tickets"):
            db.execute(text(f"DELETE FROM {t}"))
        db.commit()
    alerts._take_errors()
    mail.outbox.clear()
    yield s
    mail.outbox.clear()


def _keys(db):
    return sorted(p.key for p in alerts.run_once(db))


def _add_mail(db, hours_ago=0, **counts):
    cols = ", ".join(counts)
    vals = ", ".join(f":{k}" for k in counts)
    db.execute(text(f"INSERT INTO mail_counts (hour, {cols}) VALUES "
                    f"(date_trunc('hour', now() - make_interval(hours => :h)), {vals}) "
                    f"ON CONFLICT (hour) DO UPDATE SET " + ", ".join(f"{k} = mail_counts.{k} + :{k}" for k in counts)),
               {"h": hours_ago, **counts})
    db.commit()


def _job(db, pid, **cols):
    job_id = uuid.uuid4()
    db.execute(text("INSERT INTO transcription_jobs (id, project_id, title, filename, model, status) "
                    "VALUES (:i, :p, 't', 'a.mp3', 'm', 'queued')"), {"i": job_id, "p": pid})
    sets = ", ".join(f"{k} = {v}" for k, v in cols.items())
    db.execute(text(f"UPDATE transcription_jobs SET {sets} WHERE id = :i"), {"i": job_id})
    db.commit()
    return job_id


def test_sending_counts_each_email_and_never_the_address(on):
    assert mail.deliver(mail.Mail("someone@example.com", "Hello", "Body"))
    with SessionLocal() as db:
        row = db.execute(text("SELECT sum(sent), sum(failed) FROM mail_counts")).one()
        assert tuple(row) == (1, 0)
        assert "someone" not in json.dumps([list(r) for r in db.execute(text("SELECT * FROM mail_counts"))],
                                           default=str)


def test_failed_sends_are_counted_and_become_an_alert(on, monkeypatch):
    monkeypatch.setattr(mail, "_deliver", lambda m, s: False)
    for _ in range(3):
        assert not mail.deliver(mail.Mail("someone@example.com", "Hello", "Body"))
    monkeypatch.undo()
    s = get_settings()
    monkeypatch.setattr(s, "mail_backend", "memory")
    monkeypatch.setattr(s, "alert_email", "ops@example.com")
    with SessionLocal() as db:
        assert _keys(db) == ["email_failing"]
    (m,) = mail.outbox
    assert m.subject == "[Vaundro alert] 3 email(s) could not be sent" and "someone" not in m.body


def test_two_failures_are_not_an_alert(on):
    with SessionLocal() as db:
        _add_mail(db, failed=2, sent=5)
        assert _keys(db) == []


def test_bounce_rate(on):
    with SessionLocal() as db:
        for d in range(1, 8):  # a usual week, so 100 in a day isn't also a spike
            _add_mail(db, hours_ago=24 * d + 2, sent=60)
        _add_mail(db, hours_ago=3, sent=100, bounced=2)
        assert _keys(db) == []
        _add_mail(db, hours_ago=3, bounced=2)
        assert _keys(db) == ["email_bounces"]
    assert "4 of 100 emails bounced" in mail.outbox[0].subject


def test_any_spam_report_is_an_alert_on_a_small_server(on):
    with SessionLocal() as db:
        _add_mail(db, hours_ago=5, sent=10, complained=1)
        assert _keys(db) == ["email_complaints"]


def test_email_spike_compares_with_the_week_before(on):
    with SessionLocal() as db:
        for d in range(1, 8):
            _add_mail(db, hours_ago=24 * d + 2, sent=30)
        _add_mail(db, hours_ago=1, sent=80)          # under 3x the 30 a day
        assert _keys(db) == []
        _add_mail(db, hours_ago=1, sent=20)          # 100 >= 90
        assert _keys(db) == ["spike_email"]
    assert "100 emails sent in a day (usually 30)" in mail.outbox[0].subject


def test_a_quiet_server_is_not_alarmed_by_its_first_busy_day(on):
    with SessionLocal() as db:
        _add_mail(db, hours_ago=1, sent=40)          # nothing the week before, but under the floor of 60
        assert _keys(db) == []


def test_transcription_spike(on, client):
    ws, _ = make_project(client)
    with SessionLocal() as db:
        db.execute(text("INSERT INTO transcription_usage (workspace_id, seconds, recorded_at) VALUES "
                        "(:w, 3600, now() - interval '3 days'), (:w, 4 * 3600, now() - interval '2 hours')"),
                   {"w": ws["id"]})
        db.commit()
        assert _keys(db) == ["spike_transcription"]
    m = mail.outbox[0]
    assert "4.0 hours transcribed in a day" in m.subject and "1 workspace(s)" in m.body


def test_failed_after_retry_is_one_alert_with_no_resolved_mail(on, client):
    _, proj = make_project(client)
    with SessionLocal() as db:
        _job(db, proj["id"], status="'failed'", error="'about the file'", finished_at="now()")  # not the server's
        assert _keys(db) == []
        _job(db, proj["id"], status="'failed'", server_fault="true", finished_at="now()", retried_at="now()",
             attempts="2")
        assert _keys(db) == ["transcription_failed"]
        assert _keys(db) == ["transcription_failed"]  # not sent again
        assert len(mail.outbox) == 1 and "1 recording(s) failed to transcribe after a retry" in mail.outbox[0].subject
        db.execute(text("UPDATE transcription_jobs SET finished_at = now() - interval '2 hours'"))
        db.execute(text("UPDATE alert_state SET last_sent = now() - interval '2 hours'"))
        db.commit()
        assert _keys(db) == []
        assert db.scalar(text("SELECT count(*) FROM alert_state")) == 0
    assert len(mail.outbox) == 1  # an event: no "Resolved" email


def test_stuck_queue_with_a_worker_running(on, client, monkeypatch):
    monkeypatch.setattr(on, "transcribe", "worker")
    _, proj = make_project(client)
    with SessionLocal() as db:
        db.execute(text("DELETE FROM transcription_workers"))
        db.execute(text("INSERT INTO transcription_workers (id, models, seen_at) VALUES ('w1', '{}', now())"))
        db.commit()
        _job(db, proj["id"], created_at="now() - interval '2 hours'")
        assert _keys(db) == ["transcription_queue_stuck"]
        db.execute(text("DELETE FROM transcription_workers"))
        db.commit()
        assert _keys(db) == ["worker_down"]  # no worker at all is the older, plainer alert


# --- Resend's webhook ------------------------------------------------------------------------------------------

SECRET = "whsec_" + base64.b64encode(b"resend-test-secret-0123456789").decode()


def _signed(body: bytes, secret=SECRET, ts=None):
    ts = str(int(ts if ts is not None else time.time()))
    msg_id = "msg_" + uuid.uuid4().hex
    key = base64.b64decode(secret[len("whsec_"):])
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"svix-id": msg_id, "svix-timestamp": ts, "svix-signature": f"v1,{sig}", "content-type": "application/json"}


def test_resend_webhook_is_off_without_its_secret(client):
    assert client.post(ops_responses.RESEND_WEBHOOK_PATH, content=b"{}").status_code == 404


def test_resend_webhook_counts_bounces_and_refuses_bad_signatures(on, client, monkeypatch):
    monkeypatch.setattr(on, "resend_webhook_secret", SecretStr(SECRET))
    body = json.dumps({"type": "email.bounced", "data": {"to": ["gone@example.com"], "subject": "Reset"}}).encode()
    r = client.post(ops_responses.RESEND_WEBHOOK_PATH, content=body, headers=_signed(body))
    assert r.status_code == 200, r.text  # no Origin header, like Resend: the signature is the check
    other = "whsec_" + base64.b64encode(b"someone-else").decode()
    assert client.post(ops_responses.RESEND_WEBHOOK_PATH, content=body,
                       headers=_signed(body, secret=other)).status_code == 400
    assert client.post(ops_responses.RESEND_WEBHOOK_PATH, content=body,
                       headers=_signed(body, ts=time.time() - 3600)).status_code == 400
    for kind in ("email.complained", "email.delivered", "email.failed"):
        b = json.dumps({"type": kind}).encode()
        assert client.post(ops_responses.RESEND_WEBHOOK_PATH, content=b, headers=_signed(b)).status_code == 200
    with SessionLocal() as db:
        row = db.execute(text("SELECT sum(bounced), sum(complained), sum(failed), sum(sent) FROM mail_counts")).one()
    assert tuple(row) == (1, 1, 1, 0)


def test_ops_page_shows_the_counts(on, client):
    with SessionLocal() as db:
        _add_mail(db, sent=12, failed=1, bounced=2)
        summary = ops_responses.summary(db)
    assert summary["sent"] == 12 and summary["bounced"] == 2 and "retried" in summary

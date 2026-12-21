"""Alerts by email (app/alerts.py). Mail goes to app.mail.outbox; nothing is sent."""
import socket
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import alerts, backups, mail
from app.config import Settings, get_settings
from app.db import SessionLocal, engine
from app.models import BackupRun


@pytest.fixture
def on(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "mail_backend", "memory")
    monkeypatch.setattr(s, "alert_email", "ops@example.com")
    with SessionLocal() as db:
        db.execute(text("DELETE FROM alert_state"))
        db.execute(text("DELETE FROM backup_runs"))
        db.execute(text("DELETE FROM mail_counts"))           # other tests' email and transcription would
        db.execute(text("DELETE FROM transcription_usage"))   # look like a spike (app/ops_responses.py)
        db.execute(text("DELETE FROM support_tickets"))       # or late support requests
        db.commit()
    alerts._take_errors()
    mail.outbox.clear()
    yield s
    mail.outbox.clear()
    alerts._take_errors()


def _backups_on(monkeypatch, s):
    for k, v in dict(backup_s3_endpoint="https://storage.example.com", backup_s3_bucket="b",
                     backup_s3_access_key_id="k", backup_s3_secret_access_key=SecretStr("secret"),
                     backup_age_recipient="age1" + "q" * 58).items():
        monkeypatch.setattr(s, k, v)
    # Pretend pg_dump and age are installed, as they are in the image: CI runners and dev machines may lack
    # age, which would add a "backup_setup" alert this test isn't about.
    monkeypatch.setattr(backups.shutil, "which", lambda tool: f"/usr/bin/{tool}")


def test_off_unless_set():
    assert not alerts.enabled(Settings())
    assert not alerts.enabled(Settings(alert_email="ops@example.com"))      # no email set up
    assert alerts.enabled(Settings(alert_email="ops@example.com", smtp_host="smtp.example.com"))
    assert not alerts.enabled(Settings(alert_email="ops@example.com", smtp_host="smtp.example.com", demo_mode=True))


def test_a_problem_is_sent_once_repeated_then_resolved(on, monkeypatch):
    _backups_on(monkeypatch, on)
    with SessionLocal() as db:
        found = alerts.run_once(db)
        assert [p.key for p in found] == ["backup_stale"]
        assert len(mail.outbox) == 1
        m = mail.outbox[0]
        assert m.to == "ops@example.com" and m.subject == "[Vaundro alert] The nightly database copy has not succeeded for over a day"

        alerts.run_once(db)                     # still broken: no second email yet
        assert len(mail.outbox) == 1

        db.execute(text("UPDATE alert_state SET last_sent = now() - interval '13 hours'"))
        db.commit()
        alerts.run_once(db)                     # repeated after ALERT_REPEAT_HOURS
        assert mail.outbox[-1].subject.startswith("[Vaundro alert] Still:") and "This started" in mail.outbox[-1].body

        now = datetime.now(timezone.utc)
        db.add(BackupRun(ok=True, key="k", bytes=1, finished_at=now))
        db.commit()
        assert alerts.run_once(db) == []
        assert mail.outbox[-1].subject == "[Vaundro alert] Resolved: The nightly database copy has not succeeded for over a day"
        assert db.scalar(text("SELECT count(*) FROM alert_state")) == 0
        assert len(mail.outbox) == 3


def test_server_errors_by_route_pattern_never_the_address(on, app, monkeypatch):
    def boom(token: str):
        raise RuntimeError("kaboom")
    app.add_api_route("/__boom/{token}", boom)
    try:
        c = TestClient(app, raise_server_exceptions=False)
        for _ in range(5):
            assert c.get("/__boom/secret-token-123").status_code == 500
    finally:
        app.router.routes = [r for r in app.router.routes if getattr(r, "path", "") != "/__boom/{token}"]
    with SessionLocal() as db:
        found = alerts.run_once(db)
    assert [p.key for p in found] == [alerts.ERROR_KEY]
    (m,) = mail.outbox
    assert "5 server errors" in m.subject
    assert "5 x RuntimeError on /__boom/{token}" in m.body
    assert "secret-token-123" not in m.body and "kaboom" not in m.body


def test_few_errors_are_not_an_alert(on):
    alerts.note_error("RuntimeError", "/x")
    with SessionLocal() as db:
        assert alerts.run_once(db) == []
    assert not mail.outbox


def test_site_down(on, monkeypatch):
    with socket.socket() as sock:  # a port nothing listens on
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    monkeypatch.setattr(on, "alert_watch_url", f"http://127.0.0.1:{port}/healthz")
    with SessionLocal() as db:
        found = alerts.run_once(db)
    assert [p.key for p in found] == ["site_down"]
    assert "is not answering" in mail.outbox[0].subject


def test_a_service_without_the_backup_settings_does_not_resolve_its_alert(on, monkeypatch):
    # The web app (backup settings) and the worker (none) share alert_state: no Resolved/alert flip-flop.
    _backups_on(monkeypatch, on)
    worker = on.model_copy(update={"backup_s3_endpoint": None})
    with SessionLocal() as db:
        alerts.run_once(db)                     # web app: backup_stale opens
        for _ in range(3):
            assert alerts.run_once(db, worker) == []
            alerts.run_once(db)
    assert [m.subject for m in mail.outbox] == ["[Vaundro alert] The nightly database copy has not succeeded for over a day"]


def test_only_one_container_checks_at_a_time(on):
    alerts.note_error("RuntimeError", "/x")
    with engine.connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:k)"), {"k": alerts.LOCK_KEY})
        try:
            with SessionLocal() as db:
                assert alerts.run_once(db) == []
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": alerts.LOCK_KEY})
    assert alerts._take_errors()  # kept for the next check


def test_test_alert(on):
    assert alerts.send_test()
    assert mail.outbox[0].subject == "[Vaundro alert] Test"

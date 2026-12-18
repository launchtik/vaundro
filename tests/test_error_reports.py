"""Error reports to Sentry (app/error_reports.py, docs/error-reports.md).

Real events go through the real SDK into a fake transport, and the tests read exactly what would have been
sent: the error's type, stack trace and route, and none of the private things around it.
"""
import json
import logging
import os
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, text

from app import cli, error_reports
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import AuditEvent
from tests.conftest import ORIGIN
from tests.helpers import make_project
from tests.test_ops import operator  # noqa: F401
from tests.test_transcription import FakeTranscriber, _upload, _worker, empty_queue, tx_on  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
DSN = "https://publickey@o0.ingest.de.sentry.io/0"

# What must never leave the server, whatever the error.
EMAIL = "minji.kim@customer.example"
QUOTE = "honestly the pricing page made me want to cancel"
BODY = "Interviewer: what stopped you? Participant: the export never finished"
QUERY_SECRET = "q=churn+reasons+minji"
VISITOR_IP = "203.0.113.77"
TOKEN = "vd_" + "a1B2c3D4" * 5
USER_AGENT = "Mozilla/5.0 (Macintosh) ReportsTest/7"


def _never_sent(payload: str, *extra: str):
    for secret in (EMAIL, QUOTE, "pricing page", BODY, "export never finished", "churn", VISITOR_IP, TOKEN,
                   "a1B2c3D4", USER_AGENT, "publickey", *extra):
        assert secret not in payload, f"{secret!r} was in the report"


@pytest.fixture
def reports(monkeypatch):
    """Turn reports on with a fake transport; returns start(service) -> the list of sent events."""
    from sentry_sdk.transport import Transport

    sent: list[dict] = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.type == "event":
                    sent.append(item.payload.json)
                else:
                    sent.append({"__other__": item.type})

        def flush(self, *a, **kw):
            pass

        def kill(self):
            pass

    monkeypatch.setattr(get_settings(), "sentry_dsn", SecretStr(DSN))

    def start(service="app"):
        assert error_reports.init(service, transport=Capture)
        return sent

    yield start
    error_reports.stop()


def _flush():
    import sentry_sdk
    sentry_sdk.flush(timeout=2)


def _events(sent):
    return [e for e in sent if "__other__" not in e]


# ---------- off by default ----------

def test_off_without_a_dsn_and_the_library_is_not_even_loaded():
    s = Settings(_env_file=None)
    assert s.sentry_dsn is None and not error_reports.enabled(s)
    assert error_reports.init("app", settings=s) is False
    env = {k: v for k, v in os.environ.items() if not k.startswith("SENTRY_")}
    out = subprocess.run([sys.executable, "-c", "import sys, app.main; print('sentry_sdk' in sys.modules)"],
                         cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout.strip()
    assert out == "False"


def test_blank_dsn_is_off():
    assert not error_reports.enabled(Settings(_env_file=None, sentry_dsn="  "))


def test_command_line_test_says_when_off(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["error-reports", "test"])
    assert "SENTRY_DSN" in str(e.value)


# ---------- what a report holds ----------

def test_server_error_is_reported_without_anything_private(app, client, reports):
    sent = reports("app")

    async def boom(project_id: str, request: Request):
        await request.body()
        note = QUOTE
        raise ValueError(f"could not save the note by {EMAIL} from {VISITOR_IP}: '{note}' with {TOKEN}")

    app.router.add_api_route("/p/{project_id}/sentry-test", boom, methods=["POST"])
    try:
        with TestClient(app, raise_server_exceptions=False, headers=ORIGIN) as c:
            c.cookies.update(client.cookies)
            r = c.post(f"/p/123e4567-e89b-12d3-a456-426614174000/sentry-test?{QUERY_SECRET}", content=BODY,
                       headers={"authorization": f"Bearer {TOKEN}", "x-real-ip": VISITOR_IP,
                                "x-forwarded-for": VISITOR_IP, "user-agent": USER_AGENT})
        assert r.status_code == 500
    finally:
        app.router.routes[:] = [rt for rt in app.router.routes if getattr(rt, "path", "") != "/p/{project_id}/sentry-test"]
    _flush()
    events = _events(sent)
    assert len(events) == 1
    ev = events[0]
    payload = json.dumps(ev)
    _never_sent(payload, client.cookies.get("vaundro_session") or "no-cookie-value")

    exc = ev["exception"]["values"][-1]
    assert exc["type"] == "ValueError"
    assert exc["value"] == "could not save the note by [email] from [ip]: '[text]' with [token]"
    assert any(f["function"] == "boom" and f.get("in_app") for f in exc["stacktrace"]["frames"])
    assert all("vars" not in f for f in exc["stacktrace"]["frames"])
    assert ev["transaction"] == "/p/{project_id}/sentry-test"
    assert ev["request"] == {"method": "POST"}
    assert "user" not in ev and "extra" not in ev
    assert ev["environment"] == "production" and ev["release"].startswith("vaundro@")
    assert ev["tags"]["service"] == "app"
    # nothing else went out: no sessions, no transactions, no logs
    assert [e for e in sent if "__other__" in e] == []


def test_logged_error_from_a_background_job(reports, caplog):
    caplog.set_level(logging.INFO, logger="vaundro.digest")
    sent = reports("app")
    logging.getLogger("vaundro.digest").error("digest for %s failed: %s", EMAIL, f"quoted '{QUOTE}'")
    logging.getLogger("vaundro.digest").info("an info line is a breadcrumb, not a report")
    logging.getLogger("vaundro.digest").error("second one, after the breadcrumb about %s", EMAIL)
    _flush()
    events = _events(sent)
    assert len(events) == 2
    entry = events[0]["logentry"]
    assert entry["formatted"] == "digest for [email] failed: quoted '[text]'"
    assert entry["message"] == "digest for %s failed: %s"
    assert events[0]["logger"] == "vaundro.digest"
    crumbs = events[1]["breadcrumbs"]["values"]
    assert any(c.get("message") == "an info line is a breadcrumb, not a report" for c in crumbs)
    assert all(set(c) <= {"type", "category", "level", "timestamp", "message", "data"} for c in crumbs)
    _never_sent(json.dumps(events))


def test_failed_transcription_on_the_worker_is_reported(client, tx_on, reports):  # noqa: F811
    sent = reports("transcribe")
    _, proj = make_project(client)
    _upload(client, proj["id"], name=f"call with {EMAIL}.m4a")
    _worker(FakeTranscriber(error=RuntimeError(f"decoder failed near '{QUOTE}'"))).run_once()
    with SessionLocal() as db:   # don't leave a "worker running" row for the next tests
        db.execute(text("DELETE FROM transcription_workers WHERE id = 'test-worker'"))
        db.commit()
    _flush()
    events = _events(sent)
    assert len(events) == 1
    ev = events[0]
    exc = ev["exception"]["values"][-1]
    assert exc["type"] == "RuntimeError" and exc["value"] == "decoder failed near '[text]'"
    assert ev["logentry"]["message"] == "transcription %s failed"
    assert ev["tags"]["service"] == "transcribe"
    assert all("vars" not in f for f in exc["stacktrace"]["frames"])
    _never_sent(json.dumps(ev))


def test_environment_and_release():
    base = dict(_env_file=None)
    assert error_reports.environment(Settings(**base)) == "production"
    assert error_reports.environment(Settings(**base, demo_mode=True)) == "demo"
    assert error_reports.environment(Settings(**base, staging=True)) == "staging"
    assert error_reports.environment(Settings(**base, staging=True, sentry_environment="qa")) == "qa"
    assert error_reports.release(Settings(**base, sentry_release="v9")) == "v9"


def test_release_names_the_commit(monkeypatch):
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "d9707f5abcdef0123456789abcdef0123456789a")
    assert error_reports.release(Settings(_env_file=None)).endswith("+d9707f5abcde")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "not a commit; rm -rf")
    assert "+" not in error_reports.release(Settings(_env_file=None))


def test_no_tracing_logs_or_trace_headers_on_outgoing_requests(reports):
    opts = error_reports.options("app", Settings(_env_file=None))
    assert opts["traces_sample_rate"] == 0 and opts["trace_propagation_targets"] == []
    assert opts["auto_enabling_integrations"] is False and opts["auto_session_tracking"] is False
    assert opts["max_request_body_size"] == "never"
    assert opts["data_collection"]["user_info"] is False
    assert opts["data_collection"]["stack_frame_variables"] is False
    reports("app")
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.update({k.lower(): v for k, v in self.headers.items()})
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=server.handle_request, daemon=True)
    t.start()
    urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/x?secret=1", timeout=5).close()
    t.join(5)
    server.server_close()
    assert seen and "sentry-trace" not in seen and "baggage" not in seen and "traceparent" not in seen


# ---------- checking the setup ----------

def test_operator_can_send_a_test_report(operator, reports):  # noqa: F811
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(get_settings(), "sentry_dsn", None)
        page = operator.get("/ops").text
        assert "Error reports" in page and "Send a test error report" not in page   # off: says how to turn it on
        assert "SENTRY_DSN" in page
    sent = reports("app")
    assert "Send a test error report" in operator.get("/ops").text
    r = operator.post("/ops/test-error-report", follow_redirects=False)
    assert r.status_code == 303
    _flush()
    ev = _events(sent)[-1]
    assert ev["exception"]["values"][-1]["value"] == "Vaundro test error report: error reports work"
    with SessionLocal() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "operator.test_error_report"))


def test_test_report_route_is_hidden_from_everyone_else(client):
    assert client.post("/ops/test-error-report").status_code == 404


# ---------- cleaning text ----------

@pytest.mark.parametrize("raw, cleaned", [
    ("(psycopg.errors.UniqueViolation) duplicate key value violates unique constraint \"users_email_key\"\n"
     "DETAIL:  Key (email)=(a@b.example) already exists.\n[SQL: INSERT INTO users ...]\n[parameters: {'x': 1}]",
     "(psycopg.errors.UniqueViolation) duplicate key value violates unique constraint \"users_email_key\""),
    ("insert failed [SQL: INSERT INTO notes (body) VALUES (%(body)s)] [parameters: {'body': 'secret'}]",
     "insert failed"),
    ("GET https://user:pw@api.example.com/v1/x?token=abc#f failed", "GET https://api.example.com failed"),
    ("from 2001:db8::1 and ::ffff:10.0.0.1", "from [ip] and [ip]"),
    ("at 12:34:56 on 2026-12-18", "at 12:34:56 on 2026-12-18"),
    ("call +82 10-1234-5678 now", "call [number] now"),
    ("KeyError: 'workspace_id' in app.web", "KeyError: 'workspace_id' in app.web"),
    ("KeyError: 'Minji'", "KeyError: '[text]'"),
    ("job 123e4567-e89b-12d3-a456-426614174000 failed", "job 123e4567-e89b-12d3-a456-426614174000 failed"),
    ("key sk-ant-api03-AbCdEf0123456789AbCdEf0123 rejected", "key [token] rejected"),
    ("x" * 1000, "x" * 300 + "…"),
])
def test_clean_text(raw, cleaned):
    assert error_reports.clean_text(raw) == cleaned


def test_scrub_drops_fields_it_does_not_know():
    ev = error_reports.scrub({
        "level": "error", "user": {"ip_address": VISITOR_IP, "email": EMAIL},
        "request": {"method": "GET", "url": f"https://app.vaundro.com/x?{QUERY_SECRET}", "data": BODY,
                    "cookies": {"vaundro_session": "s"}, "headers": {"User-Agent": USER_AGENT},
                    "env": {"REMOTE_ADDR": VISITOR_IP}},
        "extra": {"note": QUOTE}, "something_new": {"text": BODY},
        "contexts": {"runtime": {"name": "CPython"}, "response": {"body": QUOTE},
                     "trace": {"trace_id": "t", "span_id": "s", "data": {"url": EMAIL}}},
        "breadcrumbs": {"values": [{"type": "http", "category": "httplib", "message": EMAIL,
                                    "data": {"url": f"https://api.polar.sh/v1/c?email={EMAIL}", "method": "GET",
                                             "status_code": 500, "http.query": QUERY_SECRET}}]},
        "exception": {"values": [{"type": "E", "value": EMAIL, "stacktrace": {"frames": [
            {"function": "f", "lineno": 3, "vars": {"note": QUOTE}, "context_line": "x = 1"}]},
            "mechanism": {"type": "logging", "handled": True, "data": {"note": QUOTE}}}]},
    })
    _never_sent(json.dumps(ev))
    assert ev["request"] == {"method": "GET"}
    assert ev["contexts"] == {"runtime": {"name": "CPython"}, "trace": {"trace_id": "t", "span_id": "s"}}
    assert ev["breadcrumbs"]["values"][0]["data"] == {"url": "https://api.polar.sh", "method": "GET",
                                                     "status_code": 500}
    assert ev["exception"]["values"][0]["stacktrace"]["frames"] == [
        {"function": "f", "lineno": 3, "context_line": "x = 1"}]

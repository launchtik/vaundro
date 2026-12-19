"""In-app help (step 37) and support requests (step 37a)."""
import re
from datetime import timedelta

import httpx2
import pytest
from sqlalchemy import select, update

from app import help as help_topics
from app import mail, support
from app.ai.openai_compat import OpenAICompatProvider
from app.ai.providers import AIError, AnthropicProvider
from app.config import get_settings
from app.db import SessionLocal
from app.models import SupportMessage, SupportTemplate, SupportTicket, User
from app.transcription import jobs
from tests.test_ai import KEY, _mock
from tests.test_ai_openai import SCHEMA, server  # noqa: F401
from tests.test_ops import operator, two_factor_on  # noqa: F401


@pytest.fixture
def mail_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "base_url", "http://testserver")
    monkeypatch.setattr(s, "mail_backend", "memory")
    mail.outbox.clear()
    yield mail.outbox
    mail.outbox.clear()


@pytest.fixture(autouse=True)
def no_daily_limit(monkeypatch):
    """The signed-in owner opens many requests across these tests; only test_daily_limit checks the limit."""
    monkeypatch.setattr(support, "DAILY_TICKETS", 1000)


def open_request(c, subject="Export fails", body="The export button does nothing.", category="other", **extra):
    r = c.post("/support/new", data={"category": category, "subject": subject, "body": body, **extra},
               follow_redirects=False)
    assert r.status_code == 303, r.text
    loc = r.headers["location"]
    return int(re.search(r"/support/(\d+)", loc).group(1))


def ticket(number):
    with SessionLocal() as db:
        t = db.scalar(select(SupportTicket).where(SupportTicket.number == number))
        db.expunge(t)
        return t


# --- help topics --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("message,key", [
    ("This file isn't an audio or video recording Vaundro can read.", "tx-not-audio"),
    ("This file has no sound track.", "tx-no-sound"),
    ("The recording is 3 h long; the limit on this server is 2 h.", "tx-too-long"),
    ("The sound track in this file couldn't be read.", "tx-unreadable"),
    ("The recording is too short or silent.", "tx-silent"),
    ("No speech was found in this recording.", "tx-silent"),
    ("The transcription stopped twice before finishing (the server may have run out of memory).", "tx-stopped"),
    ("The upload didn't finish. Upload the recording again.", "tx-upload"),
    (jobs.MODEL_UNAVAILABLE, "tx-model"),
    ("Something went wrong while transcribing this recording. The details are in the server log.", "tx-other"),
])
def test_every_transcription_failure_has_a_fix(message, key):
    t = help_topics.for_transcription(message)
    assert t is not None and t.key == key
    assert t.fixes


def test_unknown_or_empty_errors_get_no_topic():
    assert help_topics.for_transcription(None) is None
    assert help_topics.for_transcription("held") is None
    assert help_topics.topic("nope") is None


def test_help_page_is_public_and_lists_every_topic(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        r = c.get("/help")
    assert r.status_code == 200
    for key in help_topics.TOPICS:
        assert f'id="{key}"' in r.text


def test_help_page_has_no_korean(client):
    assert not re.search(r"[\uac00-\ud7a3]", client.get("/help").text)


# --- AI errors carry a help topic ---------------------------------------------------------------------------

@pytest.mark.parametrize("status,body,key", [
    (401, {"error": {"message": "bad key"}}, "ai-bad-key"),
    (402, {"error": {"message": "pay up"}}, "ai-no-credit"),
    (429, {"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}}, "ai-no-credit"),
    (429, {"error": {"message": "slow down"}}, "ai-rate-limit"),
    (404, {"error": {"message": "no such model"}}, "ai-model-not-found"),
    (500, {"error": {"message": "boom"}}, "ai-provider-down"),
])
def test_openai_compatible_errors_name_a_help_topic(server, status, body, key):  # noqa: F811
    server.reply = (status, body)
    with pytest.raises(AIError) as e:
        OpenAICompatProvider(base_url=server.url, model="m", api_key=KEY).generate_json(
            system="s", prompt="p", schema=SCHEMA)
    assert e.value.help == key
    assert help_topics.topic(key) is not None


def test_anthropic_low_credit_is_named():
    def handler(request):
        return httpx2.Response(400, json={"type": "error", "error": {
            "type": "invalid_request_error",
            "message": "Your credit balance is too low to access the Anthropic API."}})

    with pytest.raises(AIError) as e:
        AnthropicProvider(api_key=KEY, http_client=_mock(handler)).generate_json(system="s", prompt="p", schema={})
    assert e.value.help == "ai-no-credit" and e.value.status == 402
    assert KEY not in e.value.message


def test_every_help_code_raised_exists():
    import pathlib
    src = "".join(pathlib.Path(p).read_text() for p in ("app/ai/providers.py", "app/ai/openai_compat.py"))
    for key in set(re.findall(r'help="([a-z-]+)"', src)):
        assert help_topics.topic(key) is not None, key


def test_flash_shows_the_fix_only_for_signed_messages(client):
    from app.web import _redirect
    loc = _redirect("/support", "The AI provider rejected the API key.", help="ai-bad-key").headers["location"]
    page = client.get(loc).text
    assert "help-fix" in page and "/help#ai-bad-key" in page
    # A help key alone, with no signed message, shows nothing.
    assert "help-fix" not in client.get("/support?help=ai-bad-key").text


# --- customer side ------------------------------------------------------------------------------------------

def test_open_reply_and_resolve(client, mail_on):
    n = open_request(client)
    page = client.get(f"/support/{n}").text
    assert "Export fails" in page and "The export button does nothing." in page and "Waiting for us" in page
    t = ticket(n)
    assert t.status == "open" and t.reply_due_at is not None and not t.priority
    assert (t.reply_due_at - t.created_at) == timedelta(hours=24)
    assert client.get("/support").text.count(f"/support/{n}") >= 1

    r = client.post(f"/support/{n}/reply", data={"body": "Still broken on Firefox."}, follow_redirects=False)
    assert r.status_code == 303
    assert "Still broken on Firefox." in client.get(f"/support/{n}").text

    r = client.post(f"/support/{n}/resolve", follow_redirects=False)
    assert r.status_code == 303
    t = ticket(n)
    assert t.status == "resolved" and t.reply_due_at is None


def test_new_request_emails_operators_without_the_message(client, mail_on, monkeypatch):
    monkeypatch.setattr(get_settings(), "operator_emails", "ops@vaundro.example, second@vaundro.example")
    n = open_request(client, body="Secret-ish detail 8812")
    sent = [m for m in mail_on if f"#{n}" in m.subject]
    assert {m.to for m in sent} == {"ops@vaundro.example", "second@vaundro.example"}
    for m in sent:
        assert "Secret-ish detail 8812" not in m.body
        assert f"/ops/support/{n}" in m.body


def test_empty_or_unknown_category_is_refused(client):
    r = client.post("/support/new", data={"category": "", "subject": "x", "body": "y"})
    assert r.status_code == 422
    r = client.post("/support/new", data={"category": "other", "subject": "", "body": "y"})
    assert r.status_code == 422


def test_troubleshooting_comes_first(client):
    page = client.get("/support/new?topic=ai").text
    assert "/help#ai-bad-key" in page
    page = client.get("/support/new?topic=transcription&about=tx-silent").text
    assert help_topics.topic("tx-silent").title in page


def test_someone_elses_request_is_not_found(client, new_client):
    n = open_request(client)
    other = new_client()
    assert other.get(f"/support/{n}").status_code == 404
    assert other.post(f"/support/{n}/reply", data={"body": "hi"}).status_code == 404
    assert other.post(f"/support/{n}/resolve").status_code == 404
    assert ticket(n).status == "open"


def test_cannot_attach_someone_elses_workspace(client, new_client):
    other = new_client()
    ws = other.post("/api/v1/workspaces", json={"name": "Theirs", "slug": "theirs-sup"}).json()
    n = open_request(client, workspace=ws["id"])
    assert ticket(n).workspace_id is None


def test_daily_limit(new_client, monkeypatch):
    client = new_client()
    monkeypatch.setattr(support, "DAILY_TICKETS", 2)
    open_request(client)
    open_request(client)
    r = client.post("/support/new", data={"category": "other", "subject": "Third", "body": "x"})
    assert r.status_code == 422 and "a lot of requests" in r.text


def test_demo_has_no_tickets(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    r = client.post("/support/new", data={"category": "other", "subject": "x", "body": "y"})
    assert r.status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(SupportTicket).where(SupportTicket.subject == "x")) is None


# --- deadlines for the reminder (step 31) -------------------------------------------------------------------

def test_overdue_and_reminded_once(client):
    n = open_request(client)
    with SessionLocal() as db:
        t = support.get(db, n)
        later = t.reply_due_at + timedelta(minutes=1)
        assert t in support.overdue(db, later)
        assert t not in support.overdue(db, t.reply_due_at - timedelta(minutes=1))
        assert t in support.due_within(db, 25, t.created_at)
        assert support.mark_reminded(db, t, later) is True
        assert support.mark_reminded(db, t, later) is False
        db.commit()


def test_customer_reply_keeps_the_earlier_deadline(client):
    n = open_request(client)
    due = ticket(n).reply_due_at
    client.post(f"/support/{n}/reply", data={"body": "more"})
    assert ticket(n).reply_due_at == due


# --- operator side ------------------------------------------------------------------------------------------

def test_queue_is_hidden_from_customers(client):
    assert client.get("/ops/support").status_code == 404
    assert client.get("/ops/support/templates").status_code == 404


def test_operator_needs_two_factor(new_client, monkeypatch):
    c = new_client()
    monkeypatch.setattr(get_settings(), "operator_emails", c.email)
    assert c.get("/ops/support").status_code == 403
    two_factor_on(c.email)
    assert c.get("/ops/support").status_code == 200


def test_operator_answers_and_customer_sees_it(client, operator, mail_on):  # noqa: F811
    n = open_request(client, subject="Login loop")
    q = operator.get("/ops/support").text
    assert "Login loop" in q
    operator.get("/ops/support/templates")
    with SessionLocal() as db:  # every operator page that shows customers' details is in the audit log
        from app.models import AuditEvent
        seen = set(db.scalars(select(AuditEvent.action).where(AuditEvent.action.like("operator.support_%"))))
    assert {"operator.support_queue_opened", "operator.support_templates_opened"} <= seen
    assert "Login loop" in operator.get(f"/ops/support/{n}").text

    r = operator.post(f"/ops/support/{n}/reply", data={"body": "Clear cookies and try again.", "then": "waiting"},
                      follow_redirects=False)
    assert r.status_code == 303
    t = ticket(n)
    assert t.status == "waiting" and t.reply_due_at is None
    page = client.get(f"/support/{n}").text
    assert "Clear cookies and try again." in page and "Waiting for you" in page
    to_customer = [m for m in mail_on if "Login loop" in m.subject and "Clear cookies" not in m.body]
    assert to_customer and f"/support/{n}" in to_customer[-1].body

    # The customer writing back puts it back on us.
    client.post(f"/support/{n}/reply", data={"body": "Didn't help."})
    assert ticket(n).status == "open"

    operator.post(f"/ops/support/{n}/status", data={"status": "resolved"})
    assert ticket(n).status == "resolved"


def test_templates(operator):  # noqa: F811
    with SessionLocal() as db:
        seeded = db.scalars(select(SupportTemplate)).all()
    assert seeded
    r = operator.post("/ops/support/templates", data={"name": "Cookies", "body": "Clear cookies, please."},
                      follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        tpl = db.scalar(select(SupportTemplate).where(SupportTemplate.name == "Cookies"))
    assert tpl is not None
    assert "Cookies" in operator.get("/ops/support/templates").text
    operator.post(f"/ops/support/templates/{tpl.id}/delete")
    with SessionLocal() as db:
        assert db.get(SupportTemplate, tpl.id) is None


def test_template_prefills_the_reply(client, operator):  # noqa: F811
    n = open_request(client)
    operator.post("/ops/support/templates", data={"name": "Prefill", "body": "Prefilled-body-771"})
    with SessionLocal() as db:
        tpl = db.scalar(select(SupportTemplate).where(SupportTemplate.name == "Prefill"))
    assert "Prefilled-body-771" in operator.get(f"/ops/support/{n}?template={tpl.id}").text


def test_ops_dashboard_counts_late_requests(client, operator):  # noqa: F811
    n = open_request(client)
    with SessionLocal() as db:
        db.execute(update(SupportTicket).where(SupportTicket.number == n).values(
            reply_due_at=SupportTicket.created_at - timedelta(hours=1)))
        db.commit()
        assert support.counts(db)["late"] >= 1
    assert 'id="support"' in operator.get("/ops").text


def test_business_plan_gets_a_shorter_deadline(client, monkeypatch):
    monkeypatch.setattr(support, "is_priority", lambda db, ws: True)
    n = open_request(client)
    t = ticket(n)
    assert t.priority and (t.reply_due_at - t.created_at) == timedelta(hours=8)


def test_deleting_the_account_deletes_its_requests(client, new_client):
    other = new_client()
    n = open_request(other)
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == other.email))
        db.delete(u)
        db.commit()
        assert support.get(db, n) is None


def test_late_requests_raise_an_alert_without_details(client):
    from app import ops_responses
    n = open_request(client, subject="Private-subject-5521")
    with SessionLocal() as db:
        assert not [p for p in ops_responses.late_support(db, get_settings()) if f"#{n}" in p[2]]
        db.execute(update(SupportTicket).where(SupportTicket.number == n).values(
            reply_due_at=SupportTicket.created_at - timedelta(hours=1)))
        db.commit()
        found = ops_responses.late_support(db, get_settings())
    assert found and found[0][0] == "support_late"
    assert "Private-subject-5521" not in found[0][1] + found[0][2]


def test_operators_are_reminded_once_before_a_reply_is_due(client, mail_on, monkeypatch):
    from app import ops_responses
    s = get_settings()
    monkeypatch.setattr(s, "operator_emails", "ops-person@example.com")
    with SessionLocal() as db:  # earlier tests' requests: already reminded, so only this one counts
        db.execute(update(SupportTicket).values(reminded_at=SupportTicket.created_at))
        db.commit()
    n = open_request(client, subject="Export-reminder-7713", body="Private words 3391.")
    mail.outbox.clear()
    with SessionLocal() as db:
        assert ops_responses.remind_support(db, s) == 0          # 24 hours left: not yet
        db.execute(update(SupportTicket).where(SupportTicket.number == n).values(
            reply_due_at=support.now() + timedelta(hours=3)))
        db.commit()
        assert ops_responses.remind_support(db, s) == 1
        assert ops_responses.remind_support(db, s) == 0          # once per deadline
    (m,) = mail.outbox
    assert m.to == "ops-person@example.com" and f"#{n}" in m.subject and "Reply due in 2 h" in m.subject
    assert "Export-reminder-7713" in m.body and f"/ops/support/{n}" in m.body
    from tests.conftest import MAIN_EMAIL
    assert "Private words" not in m.body and MAIN_EMAIL not in m.body
    mail.outbox.clear()
    with SessionLocal() as db:  # the customer writes again: a new deadline gets its own reminder
        t = db.scalar(select(SupportTicket).where(SupportTicket.number == n))
        t.reply_due_at, t.reminded_at = support.now() + timedelta(hours=1), None
        db.commit()
        assert ops_responses.remind_support(db, s) == 1


def test_no_reminder_without_email(client, monkeypatch):
    from app import ops_responses
    monkeypatch.setattr(get_settings(), "base_url", None)
    with SessionLocal() as db:
        assert ops_responses.remind_support(db, get_settings()) == 0

"""A private staging copy (STAGING=true, docs/releases.md#staging) and the MAIL_ONLY_TO limit on email."""
import pytest
from pydantic import ValidationError

from app import mail
from app.config import Settings, get_settings


@pytest.fixture
def memory_mail(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "mail_backend", "memory")
    mail.outbox.clear()
    yield s
    mail.outbox.clear()


def test_without_a_limit_everyone_gets_email(memory_mail):
    assert mail.deliver(mail.Mail("someone@example.com", "Hello", "Body"))
    assert [m.to for m in mail.outbox] == ["someone@example.com"]


def test_mail_only_to_holds_everyone_else(memory_mail, monkeypatch):
    monkeypatch.setattr(memory_mail, "mail_only_to", "me@example.com, @team.example")
    for to in ("ME@example.com", "a@team.example", "b@example.com", "c@notteam.example", "d@sub.team.example"):
        assert mail.deliver(mail.Mail(to, "Hello", "Body"))  # held is not a failure
    assert [m.to for m in mail.outbox] == ["ME@example.com", "a@team.example"]


def test_staging_with_no_limit_emails_nobody(memory_mail, monkeypatch):
    monkeypatch.setattr(memory_mail, "staging", True)
    assert mail.deliver(mail.Mail("customer@example.com", "Hello", "Body"))
    assert mail.outbox == []
    monkeypatch.setattr(memory_mail, "mail_only_to", "me@example.com")
    mail.deliver(mail.Mail("me@example.com", "Hello", "Body"))
    assert [m.to for m in mail.outbox] == ["me@example.com"]


def test_staging_refuses_real_payments():
    with pytest.raises(ValidationError, match="POLAR_SERVER=sandbox"):
        Settings(staging=True, polar_server="production")
    assert Settings(staging=True, polar_server="sandbox").staging
    assert Settings(staging=False, polar_server="production").polar_server == "production"


def test_staging_pages_carry_a_banner_and_are_never_indexed(client, monkeypatch):
    s = get_settings()
    r = client.get("/login")
    assert "Staging copy" not in r.text and "X-Robots-Tag" not in r.headers
    monkeypatch.setattr(s, "staging", True)
    r = client.get("/login")
    assert "Staging copy" in r.text
    assert r.headers["X-Robots-Tag"] == "noindex"

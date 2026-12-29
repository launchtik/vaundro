"""Email (app/mail.py): password resets by email, the sign-up address check, and billing notices.

Mail goes to app.mail.outbox (MAIL_BACKEND=memory); nothing is sent.
"""
import itertools
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import mail
from app.billing import notices
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, EmailLink, User, Workspace
from tests.conftest import MAIN_EMAIL, ORIGIN
from tests.test_billing import hosted, new_ws, put_on_plan, send_webhook, sub_event  # noqa: F401

_n = itertools.count()


@pytest.fixture
def mail_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "base_url", "http://testserver")
    monkeypatch.setattr(s, "mail_backend", "memory")
    from app import web_auth
    for t in (web_auth.link_throttle, web_auth.link_ip_throttle):
        t._fails.clear()
    mail.outbox.clear()
    yield mail.outbox
    mail.outbox.clear()


def link_in(m, path):
    found = re.search(rf"http://testserver(/{path}/[\w-]+)", m.body)
    assert found, m.body
    return found.group(1)


def fresh(app):
    return TestClient(app, headers=ORIGIN)


def test_off_without_smtp_or_base_url(client, monkeypatch):
    assert not mail.enabled()
    with fresh(client.app) as c:
        assert "vaundro reset-password" in c.get("/login").text
        assert c.get("/forgot", follow_redirects=False).headers["location"].startswith("/login")
    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "smtp.example.com")
    assert not mail.enabled()  # links would come from the Host header
    monkeypatch.setattr(s, "base_url", "http://testserver")
    assert mail.enabled()
    monkeypatch.setattr(s, "demo_mode", True)
    assert not mail.enabled()


def test_password_reset(client, new_client, mail_on):
    u = new_client()
    from tests.helpers import api_token
    raw_token = api_token(u.email)
    with fresh(client.app) as c:
        assert 'href="/forgot"' in c.get("/login").text
        # an unknown address gets the same answer and no mail
        r = c.post("/forgot", data={"email": "nobody-here@example.com"})
        assert "If an account uses that address" in r.text and not mail_on
        first = c.post("/forgot", data={"email": u.email.upper()})
        assert "If an account uses that address" in first.text and len(mail_on) == 1
        c.post("/forgot", data={"email": u.email})
        assert [m.to for m in mail_on] == [u.email, u.email]
        old, new = link_in(mail_on[0], "reset"), link_in(mail_on[1], "reset")
        assert c.get(old).status_code == 404  # a newer link replaced it
        page = c.get(new)
        assert page.status_code == 200 and u.email in page.text
        assert c.post(new, data={"password": "short"}).status_code == 400
        r = c.post(new, data={"password": "a brand new password"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
        assert c.get(new).status_code == 404  # works once
        # every device is logged out and API tokens revoked; the new password works
        assert u.get("/account", follow_redirects=False).headers["location"].startswith("/login")
        assert c.get("/api/v1/me", headers={"authorization": f"Bearer {raw_token}"}).status_code == 401
        assert c.post("/login", data={"email": u.email, "password": "a brand new password"},
                      follow_redirects=False).headers["location"] == "/"
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == u.email))
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.actor_id == uid)))
    assert {"account.password_reset_requested", "account.password_reset_by_email"} <= actions


def test_reset_link_expires_and_follows_the_address(client, new_client, mail_on):
    u = new_client()
    with fresh(client.app) as c:
        c.post("/forgot", data={"email": u.email})
        path = link_in(mail_on[-1], "reset")
        with SessionLocal() as db:
            db.execute(update(EmailLink).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
                       .where(EmailLink.email == u.email))
            db.commit()
        assert c.get(path).status_code == 404
        c.post("/forgot", data={"email": u.email})
        path = link_in(mail_on[-1], "reset")
        with SessionLocal() as db:  # the account's address changed after the link was sent
            db.execute(update(User).where(User.email == u.email).values(email=f"moved{next(_n)}@example.com"))
            db.commit()
        assert c.post(path, data={"password": "a brand new password"}).status_code == 404


def test_reset_requests_are_throttled(client, new_client, mail_on):
    u = new_client()
    with fresh(client.app) as c:
        for _ in range(5):
            assert c.post("/forgot", data={"email": u.email}).status_code == 200
        assert c.post("/forgot", data={"email": u.email}).status_code == 429
    assert len(mail_on) == 5
    # logging in still works
    assert u.get("/account").status_code == 200


def test_rolled_back_mail_is_never_sent(client, mail_on):
    with SessionLocal() as db:
        mail.queue(db, "a@example.com", "x", "y")
        db.rollback()
        db.commit()
    assert not mail_on
    with SessionLocal() as db:
        mail.queue(db, "a@example.com", "x", "y")
        db.commit()
    assert [m.to for m in mail_on] == ["a@example.com"]


@pytest.fixture
def open_signup(monkeypatch, mail_on):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    return mail_on


def test_open_signup_confirms_the_address(client, open_signup):
    email = f"signup{next(_n)}@example.com"
    with fresh(client.app) as c:
        r = c.post("/signup", data={"email": email, "name": "New", "password": "a long enough password"},
                   follow_redirects=False)
        assert r.headers["location"] == "/confirm-email"
        assert email in c.get("/confirm-email").text
        # nothing else works until the link is used: pages, the API
        assert c.get("/", follow_redirects=False).headers["location"] == "/confirm-email"
        assert c.get("/account", follow_redirects=False).headers["location"] == "/confirm-email"
        assert c.get("/api/v1/workspaces").status_code == 403
        assert len(open_signup) == 1 and open_signup[0].to == email
        first = link_in(open_signup[0], "confirm")
        c.post("/confirm-email/send")
        second = link_in(open_signup[1], "confirm")
        assert c.get(first, follow_redirects=False).headers["location"].startswith("/confirm-email")
        r = c.get(second, follow_redirects=False)
        assert r.headers["location"].startswith("/?")
        assert c.get("/account").status_code == 200
        assert c.get("/api/v1/workspaces").status_code == 200
        assert c.get("/confirm-email", follow_redirects=False).headers["location"] == "/"


def _confirmed(email):
    with SessionLocal() as db:
        return db.scalar(select(User.email_confirmed_at).where(User.email == email)) is not None


def test_opening_the_confirm_link_is_not_enough(client, open_signup, new_client):
    # someone signs up with another person's address: that person, or a mail scanner, opening the link must not
    # switch on an account whose password they never chose
    email = f"squatted{next(_n)}@example.com"
    with fresh(client.app) as c:
        c.post("/signup", data={"email": email, "password": "attacker pass 777"})
        link = link_in(open_signup[-1], "confirm")
        with fresh(client.app) as other:
            assert other.get(link, follow_redirects=False).headers["location"].startswith("/login?")
        r = new_client().get(link, follow_redirects=False)  # signed in as someone else
        assert r.headers["location"].startswith("/?") and not _confirmed(email)
        assert c.get("/account", follow_redirects=False).headers["location"] == "/confirm-email"


def test_confirm_link_works_in_another_browser(client, open_signup):
    email = f"signup{next(_n)}@example.com"
    with fresh(client.app) as c:
        c.post("/signup", data={"email": email, "password": "a long enough password"})
    with fresh(client.app) as other:
        r = other.get(link_in(open_signup[-1], "confirm"), follow_redirects=False)
        assert r.headers["location"].startswith("/login?") and not _confirmed(email)
        page = other.get(r.headers["location"]).text  # log in there, and the link carries on
        nxt = re.search(r'name="next" value="([^"]+)"', page).group(1)
        r = other.post("/login", data={"email": email, "password": "a long enough password", "next": nxt},
                       follow_redirects=False)
        assert r.headers["location"] == link_in(open_signup[-1], "confirm") == nxt
        assert other.get(nxt, follow_redirects=False).headers["location"].startswith("/?")
        assert other.get("/account").status_code == 200
    assert _confirmed(email)


def test_an_unchecked_account_is_invited_not_added(client, open_signup, new_client):
    # with open sign-up the account may be a stranger's claim on a colleague's address
    ws, email = new_ws(client), f"claimed{next(_n)}@example.com"
    with fresh(client.app) as c:
        c.post("/signup", data={"email": email, "password": "attacker pass 777"})
    old = new_client()  # an account from before the check, or made while it was off
    for who in (email, old.email):
        page = client.post(f"/w/{ws['slug']}/members/invite", data={"role": "editor", "email": who}).text
        assert "nobody has checked" in page and "/invite/" in page
    assert old.get(f"/w/{ws['slug']}").status_code == 404
    token = re.search(r"/invite/([\w-]+)", page).group(1)
    old.post(f"/invite/{token}")  # the person the link was sent to
    assert old.get(f"/w/{ws['slug']}").status_code == 200
    page = client.post(f"/w/{ws['slug']}/members/invite", data={"role": "editor", "email": old.email}).text
    assert "already a member" in page


def test_existing_accounts_are_not_asked(client, open_signup, new_client):
    assert new_client().get("/account").status_code == 200  # made directly: confirmed by default
    assert not open_signup


def test_an_invite_that_names_the_address_still_confirms_it(client, open_signup):
    # the owner can copy the link without emailing it, so it proves nothing about the mailbox (e.g. an operator's)
    ws = new_ws(client)
    email = f"inv{next(_n)}@example.com"
    inv = client.post(f"/w/{ws['slug']}/members/invite", data={"role": "editor", "email": email},
                      follow_redirects=True)
    token = re.search(r"/invite/([\w-]+)", inv.text).group(1)
    with fresh(client.app) as c:
        r = c.post("/signup", data={"email": email, "password": "a long enough password", "invite": token},
                   follow_redirects=False)
        assert r.headers["location"] == "/confirm-email"
        assert c.get("/api/v1/workspaces").status_code == 403
        assert c.get(link_in(open_signup[-1], "confirm"), follow_redirects=False).headers["location"].startswith("/")
        assert c.get(f"/w/{ws['slug']}").status_code == 200  # confirmed: in the workspace it was invited to
    assert [m.to for m in open_signup] == [email]


def test_invite_without_an_address_still_confirms_it(client, open_signup):
    # else anyone could claim someone else's address through their own workspace's invite link
    ws = new_ws(client)
    inv = client.post(f"/w/{ws['slug']}/members/invite", data={"role": "viewer", "email": ""},
                      follow_redirects=True)
    token = re.search(r"/invite/([\w-]+)", inv.text).group(1)
    email = f"squat{next(_n)}@example.com"
    with fresh(client.app) as c:
        r = c.post("/signup", data={"email": email, "password": "a long enough password", "invite": token},
                   follow_redirects=False)
        assert r.headers["location"] == "/confirm-email"
        assert c.get("/api/v1/workspaces").status_code == 403
    assert [m.to for m in open_signup] == [email]


def test_check_can_be_turned_off(client, open_signup, monkeypatch):
    monkeypatch.setattr(get_settings(), "email_check_signups", False)
    with fresh(client.app) as c:
        r = c.post("/signup", data={"email": f"nocheck{next(_n)}@example.com", "password": "a long enough password"},
                   follow_redirects=False)
        assert r.headers["location"] == "/"
    assert not open_signup


# --- billing notices ---------------------------------------------------------------------------

def test_trial_ending_notice(client, hosted, mail_on, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    soon, later = new_ws(client), new_ws(client)
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        db.execute(update(Workspace).where(Workspace.id == soon["id"]).values(created_at=now - timedelta(days=12)))
        db.execute(update(Workspace).where(Workspace.id == later["id"]).values(created_at=now - timedelta(days=5)))
        db.commit()
    assert notices.run_once() >= 1
    mine = [m for m in mail_on if soon["slug"] in m.body]
    assert len(mine) == 1 and mine[0].to == MAIN_EMAIL and "in 2 days" in mine[0].body
    assert f"http://testserver/w/{soon['slug']}/billing" in mine[0].body
    assert not [m for m in mail_on if later["slug"] in m.body]
    notices.run_once()
    assert len([m for m in mail_on if soon["slug"] in m.body]) == 1  # once per trial


def test_no_trial_notice_with_a_plan(client, hosted, mail_on, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    put_on_plan(client, ws["id"])
    with SessionLocal() as db:
        db.execute(update(Workspace).where(Workspace.id == ws["id"])
                   .values(created_at=datetime.now(timezone.utc) - timedelta(days=12)))
        db.commit()
    notices.run_once()
    assert not [m for m in mail_on if ws["slug"] in m.body]


def test_payment_failed_notice(client, hosted, mail_on):
    ws = new_ws(client)
    start = datetime.now(timezone.utc)
    sid = put_on_plan(client, ws["id"], period_start=start)
    assert not mail_on
    send_webhook(client, sub_event(ws["id"], sid=sid, status="past_due", period_start=start))
    send_webhook(client, sub_event(ws["id"], sid=sid, status="past_due", period_start=start))  # retried
    mine = [m for m in mail_on if ws["slug"] in m.body]
    assert len(mine) == 1 and "didn't go through" in mine[0].subject and "keeps working" in mine[0].body
    # paid again, then failed again in the same period: no second email; a new period gets one
    send_webhook(client, sub_event(ws["id"], sid=sid, status="active", period_start=start))
    send_webhook(client, sub_event(ws["id"], sid=sid, status="past_due", period_start=start))
    assert len([m for m in mail_on if ws["slug"] in m.body]) == 1
    nxt = start + timedelta(days=30)
    send_webhook(client, sub_event(ws["id"], sid=sid, status="active", period_start=nxt))
    send_webhook(client, sub_event(ws["id"], sid=sid, status="past_due", period_start=nxt))
    assert len([m for m in mail_on if ws["slug"] in m.body]) == 2


def test_no_billing_notices_self_hosted(client, mail_on):
    assert notices.run_once() == 0 and not notices.enabled()


# --- sending ---------------------------------------------------------------------------------

def test_smtp_delivery(monkeypatch):
    s = get_settings()
    for k, v in {"smtp_host": "smtp.example.com", "smtp_port": 587, "smtp_security": "starttls",
                 "smtp_username": "resend", "mail_from": "Vaundro <no-reply@vaundro.com>",
                 "mail_reply_to": "hello@vaundro.com", "mail_backend": "smtp"}.items():
        monkeypatch.setattr(s, k, v)
    from pydantic import SecretStr
    monkeypatch.setattr(s, "smtp_password", SecretStr("re_secret"))
    seen = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            seen["server"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            seen["tls"] = True

        def login(self, user, password):
            seen["login"] = (user, password)

        def send_message(self, msg):
            seen["msg"] = msg

    import smtplib
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    assert mail.deliver(mail.Mail("you@example.com", "Hello", "Body text"))
    assert seen["server"] == ("smtp.example.com", 587) and seen["tls"] and seen["login"] == ("resend", "re_secret")
    msg = seen["msg"]
    assert msg["From"] == "Vaundro <no-reply@vaundro.com>" and msg["Reply-To"] == "hello@vaundro.com"
    assert msg["To"] == "you@example.com" and msg["Auto-Submitted"] == "auto-generated"
    assert "@vaundro.com>" in msg["Message-ID"]

    class Broken(FakeSMTP):
        def send_message(self, msg):
            raise smtplib.SMTPRecipientsRefused({})

    monkeypatch.setattr(smtplib, "SMTP", Broken)
    assert not mail.deliver(mail.Mail("you@example.com", "Hello", "Body text"))


def test_resend_api_delivery(monkeypatch, caplog):
    """MAIL_BACKEND=resend posts to Resend's HTTPS API (Railway Hobby blocks SMTP). Never calls the real API."""
    import io
    import json
    import urllib.error
    import urllib.request

    from pydantic import SecretStr
    s = get_settings()
    for k, v in {"mail_backend": "resend", "smtp_host": None, "resend_api_key": None,
                 "smtp_password": SecretStr("re_secret"), "mail_from": "Vaundro <no-reply@vaundro.com>",
                 "mail_reply_to": "hello@vaundro.com", "base_url": "https://app.example.com"}.items():
        monkeypatch.setattr(s, k, v)
    assert mail.enabled() and mail.can_send()
    seen = {}

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
        seen["body"] = json.loads(req.data)
        return Answer(b'{"id": "abc"}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert mail.deliver(mail.Mail("you@example.com", "Hello", "Body text"))
    assert seen["url"] == "https://api.resend.com/emails" and seen["auth"] == "Bearer re_secret"
    assert seen["body"] == {"from": "Vaundro <no-reply@vaundro.com>", "to": ["you@example.com"], "subject": "Hello",
                            "text": "Body text", "headers": {"Auto-Submitted": "auto-generated"},
                            "reply_to": "hello@vaundro.com"}

    monkeypatch.setattr(s, "resend_api_key", SecretStr("re_other"))  # its own key wins over SMTP_PASSWORD
    mail.deliver(mail.Mail("you@example.com", "Hello", "Body text"))
    assert seen["auth"] == "Bearer re_other"

    def refused(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {},
                                     io.BytesIO(b'{"message": "The vaundro.com domain is not verified."}'))

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    monkeypatch.setattr(mail, "RETRY_AFTER", (0, 0))
    with caplog.at_level("WARNING"):
        assert not mail.deliver(mail.Mail("you@example.com", "Hello", "Body text"))
    assert caplog.text.count("Resend answered 403") == 1  # refused for good: not tried again
    assert "Resend answered 403 The vaundro.com domain is not verified." in caplog.text
    assert "you@example.com" not in caplog.text and "re_other" not in caplog.text

    tries = []

    def busy_then_fine(req, timeout):  # Resend's rate limit: the same email goes through on the next try
        tries.append(1)
        if len(tries) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"{}"))
        return Answer(b'{"id": "abc"}')

    monkeypatch.setattr(urllib.request, "urlopen", busy_then_fine)
    assert mail.deliver(mail.Mail("you@example.com", "Hello", "Body text")) and len(tries) == 2

    monkeypatch.setattr(s, "mail_from", None)  # Resend needs a sender on a verified domain
    assert not mail.can_send()


def test_smtp_blocked_hint(monkeypatch, caplog):
    s = get_settings()
    for k, v in {"smtp_host": "smtp.example.com", "mail_backend": "smtp"}.items():
        monkeypatch.setattr(s, k, v)
    import smtplib

    def blocked(*a, **kw):
        raise TimeoutError("timed out")

    monkeypatch.setattr(smtplib, "SMTP", blocked)
    monkeypatch.setattr(mail, "RETRY_AFTER", (0, 0))
    with caplog.at_level("WARNING"):
        assert not mail.deliver(mail.Mail("you@example.com", "Hello", "Body text"))
    assert "MAIL_BACKEND=resend" in caplog.text

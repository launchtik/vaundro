"""Terms at sign-up (app/terms.py)."""
import itertools

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, User
from tests.conftest import ORIGIN

_n = itertools.count()
PASSWORD = "a long enough password"


@pytest.fixture
def terms_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "allow_signup", True)
    monkeypatch.setattr(s, "terms_url", "https://example.com/terms")
    monkeypatch.setattr(s, "privacy_url", "https://example.com/privacy")
    monkeypatch.setattr(s, "terms_version", "2027-02-15")
    return s


def fresh(app):
    return TestClient(app, headers=ORIGIN)


def account(email):
    with SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


def test_off_by_default(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    email = f"terms{next(_n)}@example.com"
    with fresh(client.app) as c:
        assert "agree_terms" not in c.get("/signup").text
        r = c.post("/signup", data={"email": email, "password": PASSWORD}, follow_redirects=False)
        assert r.headers["location"] == "/"
        assert c.get("/terms/accept", follow_redirects=False).headers["location"] == "/"
    assert account(email).terms_version is None


def test_sign_up_needs_the_box_and_records_the_version(client, terms_on):
    email = f"terms{next(_n)}@example.com"
    with fresh(client.app) as c:
        page = c.get("/signup").text
        assert 'name="agree_terms"' in page and "https://example.com/terms" in page
        assert "https://example.com/privacy" in page
        r = c.post("/signup", data={"email": email, "password": PASSWORD})
        assert r.status_code == 400 and "Tick the box" in r.text
        assert account(email) is None  # no account without the box
        r = c.post("/signup", data={"email": email, "password": PASSWORD, "agree_terms": "yes"},
                   follow_redirects=False)
        assert r.headers["location"] == "/"
        assert c.get("/account").status_code == 200
    u = account(email)
    assert u.terms_version == "2027-02-15" and u.terms_accepted_at is not None
    with SessionLocal() as db:
        ev = db.scalar(select(AuditEvent).where(AuditEvent.actor_id == u.id,
                                                AuditEvent.action == "account.terms_accepted"))
    assert ev is not None and ev.details.get("version") == "2027-02-15"


def test_new_version_asks_again_on_the_web_only(client, new_client, terms_on, monkeypatch):
    u = new_client()  # made before terms were on: asked on the next page
    with fresh(client.app):
        r = u.get("/account", follow_redirects=False)
        assert r.headers["location"] == "/terms/accept"
        page = u.get("/terms/accept")
        assert "One more step" in page.text and u.email in page.text
        assert u.post("/terms/accept").status_code == 400
        assert u.post("/terms/accept", data={"agree_terms": "yes"}, follow_redirects=False).headers["location"].startswith("/")
        assert u.get("/account").status_code == 200
        assert account(u.email).terms_version == "2027-02-15"

        monkeypatch.setattr(terms_on, "terms_version", "2027-06-01")
        assert u.get("/account", follow_redirects=False).headers["location"] == "/terms/accept"
        assert "updated our terms" in u.get("/terms/accept").text
        # the API keeps working for integrations in between
        assert u.get("/api/v1/workspaces").status_code == 200
        u.post("/terms/accept", data={"agree_terms": "yes"})
        assert account(u.email).terms_version == "2027-06-01"


def test_never_in_demo_mode(terms_on, monkeypatch):
    from app import terms
    assert terms.enabled()
    monkeypatch.setattr(terms_on, "demo_mode", True)
    assert not terms.enabled()
    monkeypatch.setattr(terms_on, "demo_mode", False)
    monkeypatch.setattr(terms_on, "terms_version", None)
    assert not terms.enabled()

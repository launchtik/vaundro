"""Tests run against a real Postgres (full-text search and generated columns need it).

Set TEST_DATABASE_URL to an empty database you are happy to wipe, e.g.
    TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test
"""
import os

import pytest

TEST_URL = os.environ.get("TEST_DATABASE_URL")
if os.environ.get("VAUNDRO_E2E_BASE_URL"):
    # Browser helpers import app.db. Give its lazy engine an inert URL even if a real DB is configured.
    TEST_URL = "postgresql+psycopg://localhost:1/unused"
elif not TEST_URL:
    pytest.exit("TEST_DATABASE_URL is not set", returncode=2)
os.environ["DATABASE_URL"] = TEST_URL
os.environ.setdefault("WEBHOOKS_BACKGROUND", "false")  # tests send webhook messages by hand
os.environ.setdefault("TAG_SUGGESTIONS_BACKGROUND", "false")  # tests run queued tag suggestions by hand
os.environ.setdefault("AUTOMATIONS_BACKGROUND", "false")  # tests run queued automation work by hand
os.environ.setdefault("MEANING_BACKGROUND", "false")  # tests make search-by-meaning vectors by hand

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def alembic_cfg():
    return Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))


MAIN_EMAIL = "owner@example.com"
MAIN_PASSWORD = "correct horse battery"
ORIGIN = {"origin": "http://testserver"}  # browsers send Origin on posts; the app checks it


@pytest.fixture(scope="session")
def app(alembic_cfg):
    if os.environ.get("VAUNDRO_E2E_BASE_URL"):
        pytest.fail("Remote mode only supports tests/browser and cannot reset a database")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    from app.main import app

    return app


@pytest.fixture(scope="session")
def client(app):
    """Signed in as the first account (made through /setup)."""
    with TestClient(app, headers=ORIGIN) as c:
        r = c.post("/setup", data={"email": MAIN_EMAIL, "name": "Owner", "password": MAIN_PASSWORD},
                   follow_redirects=False)
        assert r.status_code == 303, r.text
        yield c


@pytest.fixture(autouse=True)
def _fresh_trial(request):
    """The free trial is once per person (billing.claim_trial): each test that uses the shared account starts as if
    it hadn't made a workspace yet, so the first one it makes gets a trial."""
    if "client" in request.fixturenames and not os.environ.get("VAUNDRO_E2E_BASE_URL"):
        from sqlalchemy import text
        from app.db import SessionLocal
        with SessionLocal() as db:
            db.execute(text("UPDATE users SET trial_used_at = NULL"))
            db.commit()


@pytest.fixture
def new_client(app, client):
    """Factory: a TestClient signed in as a new account (client fixture runs setup first)."""
    from tests.helpers import signed_in_client
    made = []

    def make(email=None, password="another long password"):
        c = signed_in_client(app, email, password)
        made.append(c)
        return c

    yield make
    for c in made:
        c.close()


@pytest.fixture(scope="module")
def mcp_token(client):
    """The MCP server (stdio mode) acts for the owner of VAUNDRO_TOKEN."""
    from tests.helpers import api_token
    os.environ["VAUNDRO_TOKEN"] = api_token(MAIN_EMAIL)
    yield
    os.environ.pop("VAUNDRO_TOKEN", None)


@pytest.fixture(autouse=True)
def _fresh_signup_counters():
    """Every test signs up from the same address; the per-address limit on new accounts is tested on its own."""
    from app import auth, usage_web, web_auth
    for t in (web_auth.signup_throttle, web_auth.setup_throttle, auth.throttle, usage_web.visitors, usage_web.usage_tries):
        t._fails.clear()
    yield

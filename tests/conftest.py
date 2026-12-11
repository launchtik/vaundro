"""Tests run against a real Postgres (full-text search and generated columns need it).

Set TEST_DATABASE_URL to an empty database you are happy to wipe, e.g.
    TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test
"""
import os

import pytest

TEST_URL = os.environ.get("TEST_DATABASE_URL")
if not TEST_URL:
    pytest.exit("TEST_DATABASE_URL is not set", returncode=2)
os.environ["DATABASE_URL"] = TEST_URL

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def alembic_cfg():
    return Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))


@pytest.fixture(scope="session")
def client(alembic_cfg):
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    from app.main import app

    with TestClient(app) as c:
        yield c

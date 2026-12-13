"""Settings that hosting platforms fill in for us."""
import pytest

from app.config import Settings


@pytest.mark.parametrize("given", [
    "postgres://u:p@db.internal:5432/railway",
    "postgresql://u:p@db.internal:5432/railway",
    "postgresql+psycopg://u:p@db.internal:5432/railway",
])
def test_database_url_uses_psycopg3(given):
    # Railway's ${{Postgres.DATABASE_URL}} starts with postgresql://; the app only ships psycopg 3.
    s = Settings(database_url=given)
    assert s.database_url == "postgresql+psycopg://u:p@db.internal:5432/railway"


def test_other_drivers_are_left_alone():
    assert Settings(database_url="sqlite:///x.db").database_url == "sqlite:///x.db"

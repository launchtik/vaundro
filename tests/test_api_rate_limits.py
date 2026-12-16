"""API and MCP requests a minute per hosted plan (app/billing/ratelimit.py): 60, 120, 300, and 120 in the trial.

Self-hosted servers have no limit. Counts are per API token and clock minute; tests seed the count for this
minute and the next, so a minute that turns over mid-test doesn't matter.
"""
import uuid

import pytest
from fastmcp.server.auth import AccessToken
from sqlalchemy import select, text

from app import auth
from app.billing import ratelimit
from app.config import get_settings
from app.db import SessionLocal
from app.models import ApiToken, User
from tests.helpers import api_token
from tests.test_billing import hosted, new_ws, send_webhook, sub_event  # noqa: F401


@pytest.fixture(autouse=True)
def fresh_counts(app):
    ratelimit.forget()
    with SessionLocal() as db:
        db.execute(text("DELETE FROM api_rate_counts"))
        db.commit()
    yield
    ratelimit.forget()


def token_for(c):
    raw = api_token(c.email)
    with SessionLocal() as db:
        tok = db.scalar(select(ApiToken).where(ApiToken.token_hash == auth.sha256(raw)))
        return raw, tok.id, tok.user_id


def seed(token_id, n):
    with SessionLocal() as db:
        for shift in (0, 1):
            db.execute(text("""INSERT INTO api_rate_counts (token_id, minute, n)
                               VALUES (:t, date_trunc('minute', now()) + make_interval(mins => :s), :n)"""),
                       {"t": token_id, "s": shift, "n": n})
        db.commit()


def me(c, raw):
    return c.get("/api/v1/me", headers={"Authorization": f"Bearer {raw}"})


def test_self_hosted_has_no_limit(new_client):
    c = new_client()
    raw, tid, _ = token_for(c)
    seed(tid, 10_000)
    assert me(c, raw).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(text("SELECT max(n) FROM api_rate_counts")) == 10_000  # not even counted


def test_without_a_plan_a_token_gets_starters_limit(hosted, new_client):
    c = new_client()
    raw, tid, _ = token_for(c)
    seed(tid, 59)
    assert me(c, raw).status_code == 200  # the 60th
    r = me(c, raw)
    assert r.status_code == 429
    assert r.json()["detail"].startswith("too many requests: this account's plan allows 60 API and MCP requests")
    assert 1 <= int(r.headers["Retry-After"]) <= 61
    # browser pages aren't counted
    assert c.get("/account").status_code == 200 and c.get("/api/v1/me").status_code == 200


def test_the_best_plan_among_the_users_workspaces_counts(hosted, new_client):
    c = new_client()
    raw, tid, uid = token_for(c)
    ws = new_ws(c)
    ev = sub_event(ws["id"], plan="business", user_id=str(uid))
    assert send_webhook(c, ev).status_code == 202
    try:
        seed(tid, 299)
        assert me(c, raw).status_code == 200
        r = me(c, raw)
        assert r.status_code == 429 and "allows 300 API" in r.json()["detail"]
    finally:
        from datetime import datetime, timedelta, timezone
        end = sub_event(ws["id"], sid=ev["data"]["id"], plan="business", status="canceled", user_id=str(uid),
                        modified=datetime.now(timezone.utc) + timedelta(seconds=5))
        assert send_webhook(c, end).status_code == 202


def test_trial_gets_teams_limit(hosted, new_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    c = new_client()
    raw, tid, _ = token_for(c)
    new_ws(c)
    seed(tid, 119)
    assert me(c, raw).status_code == 200
    assert me(c, raw).status_code == 429


def test_each_token_has_its_own_count(hosted, new_client):
    c = new_client()
    raw1, tid1, _ = token_for(c)
    raw2, _, _ = token_for(c)
    seed(tid1, 60)
    assert me(c, raw1).status_code == 429
    assert me(c, raw2).status_code == 200


def test_old_minutes_are_cleared(hosted, new_client):
    c = new_client()
    raw, tid, _ = token_for(c)
    with SessionLocal() as db:
        db.execute(text("INSERT INTO api_rate_counts VALUES (:t, now() - interval '1 hour', 999)"), {"t": tid})
        db.commit()
    assert me(c, raw).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(text("SELECT count(*) FROM api_rate_counts WHERE n = 999")) == 0


def test_mcp_tool_calls_count_too(hosted, new_client, monkeypatch):
    from fastmcp.exceptions import ToolError

    from app import mcp_server
    c = new_client()
    _, tid, uid = token_for(c)
    at = AccessToken(token="x", client_id=str(tid), scopes=["read"], subject=str(uid), claims={"user_id": str(uid)})
    monkeypatch.setattr(mcp_server, "_http_mode", True)
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: at)
    seed(tid, 59)
    with SessionLocal() as db:
        assert mcp_server._allowed(db) == set()
        with pytest.raises(ToolError, match="Too many requests: this account's plan allows 60"):
            mcp_server._allowed(db)

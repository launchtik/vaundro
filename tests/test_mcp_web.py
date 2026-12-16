"""The MCP server inside the web app at /mcp (MCP_HTTP=true, app/mcp_server.py: web_app, WebMount).

A real JSON-RPC exchange over the app's HTTP stack: tokens, the CSRF check, the plan's request limit.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.billing import ratelimit
from app.config import get_settings
from app.db import SessionLocal
from app.main import app as fastapi_app
from tests.helpers import api_token, make_project
from tests.test_billing import hosted  # noqa: F401

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


def rpc(c, token, body):
    h = dict(HEADERS, **({"Authorization": f"Bearer {token}"} if token else {}))
    return c.post("/mcp", json=body, headers=h)


def call_tool(c, token, name, args=None):
    return rpc(c, token, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                          "params": {"name": name, "arguments": args or {}}})


@pytest.fixture
def mcp_on(monkeypatch, client):
    monkeypatch.setattr(get_settings(), "mcp_http", True)
    with TestClient(fastapi_app) as c:  # runs the lifespan, which starts the MCP app
        yield c


def test_off_by_default(client):
    assert client.post("/mcp", json=INIT, headers=HEADERS).status_code == 404


def test_token_required(mcp_on):
    r = rpc(mcp_on, None, INIT)
    assert r.status_code == 401
    assert rpc(mcp_on, "vd_not-a-token", INIT).status_code == 401


def test_tools_over_http_see_the_tokens_workspaces(mcp_on, client):
    ws, proj = make_project(client, "Web MCP study")
    token = api_token("owner@example.com")
    r = rpc(mcp_on, token, INIT)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["serverInfo"]["name"] == "Vaundro"
    r = rpc(mcp_on, token, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert {t["name"] for t in r.json()["result"]["tools"]} >= {"list_projects", "search"}
    r = call_tool(mcp_on, token, "list_projects", {"workspace": ws["slug"]})
    assert r.status_code == 200, r.text
    data = r.json()["result"]["structuredContent"]
    assert data["workspaces"][0]["projects"][0]["name"] == "Web MCP study"
    # no Origin header needed: a token isn't something a browser sends on its own
    assert "Origin" not in HEADERS


def test_another_accounts_token_sees_nothing_of_it(mcp_on, client, new_client):
    ws, _ = make_project(client, "Private study")
    other = new_client()
    r = call_tool(mcp_on, api_token(other.email), "list_projects", {"workspace": ws["slug"]})
    assert r.json()["result"]["isError"] is True


def test_plan_limit_applies(mcp_on, hosted, new_client):
    ratelimit.forget()
    other = new_client()
    token = api_token(other.email)
    with SessionLocal() as db:
        db.execute(text("DELETE FROM api_rate_counts"))
        db.execute(text("""INSERT INTO api_rate_counts (token_id, minute, n)
                           SELECT id, date_trunc('minute', now()) + make_interval(mins => s), 60
                           FROM api_tokens, generate_series(0, 1) s WHERE prefix = :p"""), {"p": token[:10]})
        db.commit()
    r = call_tool(mcp_on, token, "list_projects")
    assert r.json()["result"]["isError"] is True
    assert "Too many requests" in r.json()["result"]["content"][0]["text"]
    ratelimit.forget()

"""Organization AI governance and AI usage (app/org_ai.py, master plan step 79).

A workspace on a Business plan can't save AI settings outside its organization's policy; the organization's
instructions reach the AI system prompt; usage counts match the results tables.
"""
import uuid
from datetime import timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app import billing, org_ai
from app.ai import team
from app.ai.analysis import SYSTEM
from app.config import get_settings
from app.db import SessionLocal
from app.models import (AIResult, BillingSubscription, CrossAnswer, EvidenceCheck, Project, User,
                        Workspace)
from tests.test_billing import MAIN_EMAIL, hosted, new_ws, put_on_plan  # noqa: F401


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("test-secret"))
    monkeypatch.setattr(get_settings(), "ai_allow_private_urls", True)


def sub_of(db, ws):
    return db.get(BillingSubscription, db.get(Workspace, uuid.UUID(ws["id"])).billing_subscription_id)


def set_policy(ws, providers, servers="", instructions=""):
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.email == MAIN_EMAIL))
        org_ai.save(db, sub_of(db, ws), me, providers, servers, instructions)
        db.commit()


def test_policy_refuses_blocked_providers_and_servers(client, hosted, keys):
    biz, team_ws = new_ws(client), new_ws(client)
    put_on_plan(client, biz["id"], "business")
    put_on_plan(client, team_ws["id"], "team")
    set_policy(biz, ["openai"], "https://llm.example.com/v1, 127.0.0.1:11434")
    url = f"/api/v1/workspaces/{biz['id']}/ai-settings"
    r = client.put(url, json={"provider": "anthropic", "api_key": "sk-ant-test"})
    assert r.status_code == 422 and "doesn't allow anthropic" in r.text
    r = client.put(url, json={"provider": "openai", "base_url": "http://localhost:9/v1", "model": "m"})
    assert r.status_code == 422 and "localhost:9" in r.text
    r = client.put(url, json={"provider": "openai", "base_url": "http://127.0.0.1:11434/v1", "model": "m"})
    assert r.status_code == 200, r.text
    # A policy only binds the Business plan that set it.
    assert client.put(f"/api/v1/workspaces/{team_ws['id']}/ai-settings",
                      json={"provider": "anthropic", "api_key": "sk-ant-test"}).status_code == 200


def test_org_instructions_reach_the_prompt(client, hosted):
    biz = new_ws(client)
    put_on_plan(client, biz["id"], "business")
    with SessionLocal() as db:
        assert team.system_for(db, uuid.UUID(biz["id"]), SYSTEM) == SYSTEM
    set_policy(biz, list(org_ai.PROVIDERS), "", "Write in British English.")
    with SessionLocal() as db:
        out = team.system_for(db, uuid.UUID(biz["id"]), SYSTEM)
    assert out.startswith(SYSTEM) and "<organization_notes>\nWrite in British English.\n</organization_notes>" in out
    with pytest.raises(org_ai.PolicyError):
        set_policy(biz, [])


def test_usage_counts_match_results(client):
    a, b = new_ws(client), new_ws(client)
    with SessionLocal() as db:
        pa = Project(workspace_id=uuid.UUID(a["id"]), name="A")
        pb = Project(workspace_id=uuid.UUID(b["id"]), name="B")
        db.add_all([pa, pb])
        db.flush()
        old = billing.now() - timedelta(days=40)
        for kind in ("themes", "summary", "answer", "answer"):
            db.add(AIResult(project_id=pa.id, kind=kind, result={}, provider="fake", model="m"))
        db.add(AIResult(project_id=pa.id, kind="answer", result={}, provider="fake", model="m", created_at=old))
        db.add(AIResult(project_id=pb.id, kind="themes", result={}, provider="fake", model="m"))
        db.add(CrossAnswer(workspace_id=pa.workspace_id, question="q", project_ids=[pa.id], result={},
                           provider="fake", model="m"))
        db.add(EvidenceCheck(workspace_id=pa.workspace_id, claim="c", project_ids=[pa.id], result={}, provider="fake",
                             model="m"))
        db.commit()
        got = org_ai.usage(db, [pa.workspace_id, pb.workspace_id], org_ai.month_start())
    assert got[pa.workspace_id] == {"themes": 1, "summary": 1, "answer": 2, "cross": 1, "evidence": 1, "tags": 0}
    assert got[pb.workspace_id]["themes"] == 1 and sum(got[pb.workspace_id].values()) == 1


def test_org_page_sets_policy_and_shows_usage(client, hosted, new_client):
    from tests.test_org import _audit, _business
    sub_id, wss = _business(client)
    page = client.get("/org").text
    assert "AI policy" in page and "/org/usage" in page
    r = client.post(f"/org/{sub_id}/ai", data={"providers": ["anthropic", "azure"], "servers": "",
                                              "instructions": "Say customers."}, follow_redirects=False)
    assert r.status_code == 303
    for w in wss:
        assert _audit(uuid.UUID(w["id"]), "org_ai_policy.changed")[0].details["changes"] == [
            "providers: anthropic, azure", "instructions"]
    r = client.put(f"/api/v1/workspaces/{wss[1]['id']}/ai-settings",
                   json={"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "m"})
    assert r.status_code == 422 and "doesn't allow openai" in r.text
    usage = client.get("/org/usage")
    assert usage.status_code == 200 and wss[0]["name"] in usage.text and "Evidence checks" in usage.text
    other = new_client()
    assert other.get("/org/usage").status_code == 404
    assert other.post(f"/org/{sub_id}/ai", data={"providers": ["openai"]}).status_code == 404

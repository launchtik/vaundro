"""AI analysis: key handling, the Anthropic request shape (mock transport, no network), and
themes / summaries / Q&A on the sample interviews with the offline fake provider."""
import json
import logging

import httpx2
import pytest
from pydantic import SecretStr

from app.ai import providers
from app.ai.providers import AIError, AnthropicProvider, FakeProvider
from app.config import get_settings
from tests.helpers import load_sample_set, make_project

KEY = "sk-ant-test-0123456789-SECRETTAIL"


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "secret_key", SecretStr("test-secret"))
    monkeypatch.setattr(s, "ai_provider", "anthropic")
    monkeypatch.setattr(s, "ai_api_key", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return s


@pytest.fixture
def fake():
    p = FakeProvider()
    providers.set_provider_override(lambda db, ws_id: p)
    yield p
    providers.set_provider_override(None)


@pytest.fixture(scope="module")
def sample(client):
    return load_sample_set(client, "AI sample")


# --- settings and keys -----------------------------------------------------------

def test_key_is_write_only_and_encrypted(client, settings, caplog):
    caplog.set_level(logging.DEBUG)
    ws, _ = make_project(client)
    url = f"/api/v1/workspaces/{ws['id']}/ai-settings"
    assert client.get(url).json() == {"provider": "anthropic", "model": "claude-opus-5-5", "base_url": None,
                                      "api_version": None, "has_key": False, "key_hint": None, "source": "none",
                                      "can_save_keys": True, "notice": None}
    r = client.put(url, json={"provider": "anthropic", "api_key": KEY})
    assert r.status_code == 200 and KEY not in r.text
    assert r.json()["key_hint"] == "…TAIL" and r.json()["source"] == "workspace"
    assert KEY not in client.get(url).text

    # Saving the model again without a key keeps the saved key.
    assert client.put(url, json={"provider": "anthropic", "model": "claude-sonnet-5-5"}).json()["has_key"]

    from sqlalchemy import text

    from app.db import SessionLocal
    with SessionLocal() as db:
        stored = db.execute(text("SELECT api_key_encrypted FROM workspace_ai_settings WHERE workspace_id = :w"),
                            {"w": ws["id"]}).scalar()
        assert stored and KEY not in stored
        import uuid
        p = providers.get_provider(db, uuid.UUID(ws["id"]))
        assert isinstance(p, AnthropicProvider) and p.api_key == KEY and p.model == "claude-sonnet-5-5"
        assert KEY not in repr(p)
    assert KEY not in caplog.text

    assert client.delete(url).status_code == 204
    assert client.get(url).json()["source"] == "none"


def test_cannot_save_key_without_secret(client, settings, monkeypatch):
    monkeypatch.setattr(settings, "secret_key", None)
    ws, _ = make_project(client)
    r = client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings", json={"api_key": KEY})
    assert r.status_code == 400 and "SECRET_KEY" in r.json()["detail"]
    assert client.get(f"/api/v1/workspaces/{ws['id']}/ai-settings").json()["can_save_keys"] is False


def test_server_key_and_missing_key(client, settings, monkeypatch):
    ws, proj = make_project(client)
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "anything?"})
    assert r.status_code == 400 and "not set up" in r.json()["detail"]
    monkeypatch.setattr(settings, "ai_api_key", SecretStr(KEY))
    assert client.get(f"/api/v1/workspaces/{ws['id']}/ai-settings").json()["source"] == "server"


# --- Anthropic request shape -------------------------------------------------------

def _mock(handler):
    return httpx2.Client(transport=httpx2.MockTransport(handler))


def test_anthropic_request_shape(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.example")
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["headers"] = request.headers
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps({"themes": []})}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5}})

    p = AnthropicProvider(api_key=KEY, effort="high", http_client=_mock(handler))
    assert p.generate_json(system="sys", prompt="TASK: themes", schema={"type": "object"}) == {"themes": []}
    b = seen["body"]
    assert b["model"] == "claude-opus-5-5" and b["system"] == "sys"
    assert b["thinking"] == {"type": "adaptive"}
    assert b["output_config"] == {"effort": "high", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert b["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen["headers"]["anthropic-beta"]
    assert seen["headers"]["authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("status,stop,expect", [
    (401, None, "rejected"), (404, None, "not found"), (200, "refusal", "declined"), (200, "max_tokens", "cut off")])
def test_anthropic_errors_are_friendly_and_keyless(status, stop, expect, caplog):
    def handler(request):
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": f"bad key {KEY}"}})
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "{}"}], "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}})

    p = AnthropicProvider(api_key=KEY, http_client=_mock(handler))
    with pytest.raises(AIError) as e:
        p.generate_json(system="s", prompt="p", schema={})
    assert expect in e.value.message.lower() and KEY not in e.value.message
    assert KEY not in caplog.text


def test_mid_output_fallback_reads_only_the_fallback_answer():
    # The declined model's partial JSON comes before the `fallback` block; it must be skipped.
    def handler(request):
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-4-8",
            "content": [{"type": "text", "text": '{"themes": [{"na'},
                        {"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-4-8"}},
                        {"type": "text", "text": json.dumps({"themes": []})}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}})

    p = AnthropicProvider(api_key=KEY, http_client=_mock(handler))
    assert p.generate_json(system="s", prompt="p", schema={}) == {"themes": []}


def test_no_fallbacks_for_models_without_them():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "content": [{"type": "text", "text": "{}"}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}})

    AnthropicProvider(api_key=KEY, model="claude-haiku-5-5", http_client=_mock(handler)).generate_json(
        system="s", prompt="p", schema={})
    assert "fallbacks" not in seen["body"]


# --- analysis on the sample interviews -------------------------------------------

def test_themes_on_sample(client, sample, fake):
    _, proj = sample
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/themes")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["kind"] == "themes" and out["provider"] == "fake"
    themes = {t["name"]: t for t in out["result"]["themes"]}
    assert len(themes["Mobile"]["highlights"]) == 4  # the fake groups by first tag
    # Highlights share a created_at when imported together, so their order varies; one from the
    # Dovetail CSV may have no transcript. Check one that has.
    h = next(h for h in themes["Mobile"]["highlights"] if h["transcript_id"])
    assert h["text"] and h["transcript_title"] and h["participant"]
    assert out["result"]["highlight_count"] == 14

    # Theme -> project tag, idempotent.
    tag = client.post(f"/api/v1/projects/{proj['id']}/ai/results/{out['id']}/themes/0/tag").json()
    again = client.post(f"/api/v1/projects/{proj['id']}/ai/results/{out['id']}/themes/0/tag").json()
    assert tag["tag_id"] == again["tag_id"] and again["tagged"] == 0


def test_summary_quotes_are_located(client, sample, fake):
    _, proj = sample
    transcripts = {t["title"]: t for t in client.get(f"/api/v1/projects/{proj['id']}/transcripts").json()}
    tid = transcripts["Hana Kim Bakery"]["id"]
    r = client.post(f"/api/v1/projects/{proj['id']}/transcripts/{tid}/ai/summary")
    assert r.status_code == 200, r.text
    body = client.get(f"/api/v1/projects/{proj['id']}/transcripts/{tid}").json()["body"]
    points = r.json()["result"]["key_points"]
    assert points and all(p["verified"] for p in points)
    for p in points:
        assert body[p["start_offset"]:p["end_offset"]] == p["quote"]
    assert points[0]["start_ms"] == 8000  # Hana's first turn in the VTT
    saved = client.get(f"/api/v1/projects/{proj['id']}/ai/results", params={"kind": "summary", "transcript_id": tid}).json()
    assert saved[0]["id"] == r.json()["id"]


def test_ask_cites_exact_quotes(client, sample, fake):
    _, proj = sample
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "What do they say about pricing?"})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["scope"] == {"transcripts_used": 6, "transcripts_total": 6}
    assert res["citations"] and all(c["verified"] for c in res["citations"])
    for c in res["citations"]:
        t = client.get(f"/api/v1/projects/{proj['id']}/transcripts/{c['transcript_id']}").json()
        assert t["body"][c["start_offset"]:c["end_offset"]] == c["quote"]
        assert "pric" in c["quote"].lower()
    assert "[1]" in res["answer"]


def test_invented_quote_is_flagged(client, sample):
    class Liar:
        name, model = "fake", "liar"

        def generate_json(self, **kw):
            return {"answer": "Everyone loves it [1].", "citations": [{"passage_id": "P2", "quote": "I love this app so much"}]}

    providers.set_provider_override(lambda db, ws: Liar())
    try:
        _, proj = sample
        res = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "Do they love it?"}).json()["result"]
    finally:
        providers.set_provider_override(None)
    assert res["citations"][0]["verified"] is False and res["citations"][0]["start_offset"] is None


def test_limits(client, sample, fake, monkeypatch):
    _, proj = sample
    monkeypatch.setattr(get_settings(), "ai_max_input_chars", 1500)
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/themes")
    assert r.status_code == 413 and "AI_MAX_INPUT_CHARS" in r.json()["detail"]
    # Q&A narrows to the interviews that match the question and says so.
    monkeypatch.setattr(get_settings(), "ai_max_input_chars", 6000)
    res = client.post(f"/api/v1/projects/{proj['id']}/ai/ask", json={"question": "bank connection"}).json()["result"]
    assert 0 < res["scope"]["transcripts_used"] < res["scope"]["transcripts_total"] == 6


def test_themes_need_highlights(client, fake):
    _, proj = make_project(client)
    r = client.post(f"/api/v1/projects/{proj['id']}/ai/themes")
    assert r.status_code == 422 and "highlight" in r.json()["detail"]


def test_blank_env_values_count_as_unset(monkeypatch):
    from app.config import Settings
    for k in ("SECRET_KEY", "AI_API_KEY", "AI_MODEL"):
        monkeypatch.setenv(k, "")
    s = Settings(_env_file=None)
    assert s.secret_key is None and s.ai_api_key is None and s.ai_model is None


def test_anthropic_wrong_shaped_answer_saves_nothing():
    # QC a5 L4: the OpenAI-compatible path refused this already; the Anthropic path saved an empty result.
    def handler(request):
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps({"foo": "bar"})}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

    schema = {"type": "object", "required": ["themes"], "properties": {"themes": {"type": "array"}}}
    p = AnthropicProvider(api_key=KEY, http_client=_mock(handler))
    with pytest.raises(AIError) as e:
        p.generate_json(system="s", prompt="p", schema=schema)
    assert e.value.status == 502 and "wrong format" in e.value.message and "themes" in e.value.message

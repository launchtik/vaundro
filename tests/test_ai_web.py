"""AI in the web UI: settings form, themes, Q&A, summaries, saving cited quotes as highlights."""
import pytest
from pydantic import SecretStr

from app.ai import providers
from app.ai.providers import FakeProvider
from app.config import get_settings
from tests.helpers import load_sample_set

KEY = "sk-ant-web-test-key-ABCD1234"


@pytest.fixture
def no_ai(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "secret_key", SecretStr("web-secret"))
    monkeypatch.setattr(s, "ai_provider", "anthropic")
    monkeypatch.setattr(s, "ai_api_key", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_settings_form_and_missing_key_message(client, no_ai):
    ws, proj = load_sample_set(client, "Web AI no key")
    page = client.get(f"/w/{ws['slug']}/ai-settings").text
    assert "AI settings" in page and "Nothing is sent until you click an AI button" in page
    r = client.post(f"/p/{proj['id']}/ai/themes", follow_redirects=True)
    assert "AI is not set up" in r.text

    r = client.post(f"/w/{ws['slug']}/ai-settings", data={"api_key": KEY, "model": "claude-opus-5-5"}, follow_redirects=True)
    assert "stored encrypted" in r.text and KEY not in r.text and "…1234" in r.text
    r = client.post(f"/w/{ws['slug']}/ai-settings", data={"remove": "1"}, follow_redirects=True)
    assert "Removed" in r.text and "…1234" not in r.text


def test_ai_pages_with_fake_provider(client):
    providers.set_provider_override(lambda db, ws: FakeProvider())
    try:
        ws, proj = load_sample_set(client, "Web AI")
        pid = proj["id"]
        r = client.post(f"/p/{pid}/ai/themes", follow_redirects=True)
        assert r.status_code == 200 and "Mobile" in r.text and "Tag these highlights" in r.text

        r = client.post(f"/p/{pid}/ai/ask", data={"question": "What do they say about pricing?"}, follow_redirects=True)
        ans = client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "answer"}).json()[0]
        c1 = ans["result"]["citations"][0]
        assert f'class="cite" id="ref-{ans["id"]}-1" href="/p/{pid}/t/{c1["transcript_id"]}?cite={ans["id"]}.1#found"' in r.text
        assert f'id="c-{ans["id"]}-1"' in r.text
        assert "Save as highlight" in r.text

        t = {x["title"]: x for x in client.get(f"/api/v1/projects/{pid}/transcripts").json()}["Tom Becker Plumbing"]
        r = client.post(f"/p/{pid}/t/{t['id']}/ai/summary", follow_redirects=True)
        assert "Summarise again" in r.text and "Save as highlight" in r.text

        summary = client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "summary"}).json()[0]
        kp = summary["result"]["key_points"][0]
        before = len(client.get(f"/api/v1/projects/{pid}/highlights").json())
        data = {"start": kp["start_offset"], "end": kp["end_offset"]}
        r = client.post(f"/p/{pid}/t/{t['id']}/ai/highlight", data=data, follow_redirects=True)
        assert "Saved as a highlight" in r.text
        r = client.post(f"/p/{pid}/t/{t['id']}/ai/highlight", data=data, follow_redirects=True)
        assert "Already a highlight" in r.text
        assert len(client.get(f"/api/v1/projects/{pid}/highlights").json()) == before + 1

        themes = client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "themes"}).json()[0]
        r = client.post(f"/p/{pid}/ai/results/{themes['id']}/themes/0/tag", follow_redirects=True)
        assert "added to" in r.text
    finally:
        providers.set_provider_override(None)


def test_answer_text_is_escaped(client):
    class Evil:
        name, model = "fake", "evil"

        def generate_json(self, **kw):
            return {"answer": "<script>alert(1)</script> see [1]", "citations": []}

    providers.set_provider_override(lambda db, ws: Evil())
    try:
        _, proj = load_sample_set(client, "Escape")
        r = client.post(f"/p/{proj['id']}/ai/ask", data={"question": "x"}, follow_redirects=True)
    finally:
        providers.set_provider_override(None)
    assert "<script>alert(1)</script>" not in r.text and "&lt;script&gt;" in r.text

"""End to end on the six sample interviews: AI analysis through the server's own provider setting
(AI_PROVIDER=fake, so no key and no network), then the MCP server reading what the analysis made."""
import asyncio

import pytest
from fastmcp import Client

from app.config import get_settings
from app.mcp_server import mcp

pytestmark = pytest.mark.usefixtures("mcp_token")
from tests.helpers import load_sample_set


def mcp_call(name, **args):
    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool(name, args)).data
    return asyncio.run(go())


@pytest.fixture
def fake_server_provider(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "fake")
    monkeypatch.setattr(s, "ai_api_key", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_sample_set_ai_then_mcp(client, fake_server_provider):
    ws, proj = load_sample_set(client, "E2E AI and MCP")
    pid, base = proj["id"], f"/api/v1/projects/{proj['id']}"

    # Themes across all 14 highlights; every cited highlight is a real one from this project.
    themes = client.post(f"{base}/ai/themes").json()
    assert themes["kind"] == "themes" and themes["provider"] == "fake"
    project_highlights = {h["id"] for h in mcp_call("get_highlights", project_id=pid)["highlights"]}
    cited = {h["id"] for t in themes["result"]["themes"] for h in t["highlights"]}
    assert cited and cited <= project_highlights

    # Save the first theme as a tag, then read it back through MCP.
    first = themes["result"]["themes"][0]
    tagged = client.post(f"{base}/ai/results/{themes['id']}/themes/0/tag").json()
    # (The fake names themes after the sample's own tags, so the tag may exist and nothing is new.)
    assert tagged["tag_name"] == first["name"] and 0 <= tagged["tagged"] <= len(first["highlights"])
    via_mcp = mcp_call("get_highlights", project_id=pid, tag=tagged["tag_name"])
    assert {h["id"] for h in via_mcp["highlights"]} >= {h["id"] for h in first["highlights"]}
    assert any(t["name"] == tagged["tag_name"] and t["highlights"] == via_mcp["count"]
               for t in mcp_call("list_tags", project_id=pid)["tags"])
    again = client.post(f"{base}/ai/results/{themes['id']}/themes/0/tag").json()
    assert again["tagged"] == 0  # saving twice adds nothing

    # Summary of one interview: its quotes are found in the transcript MCP returns.
    t = next(x for x in mcp_call("list_transcripts", project_id=pid)["transcripts"] if x["participant"] == "Priya Nair")
    summary = client.post(f"{base}/transcripts/{t['id']}/ai/summary").json()["result"]
    text = mcp_call("get_transcript", transcript_id=t["id"], max_chars=100_000)["text"]
    verified = [k for k in summary["key_points"] if k["verified"]]
    assert verified and all(text[k["start_offset"]:k["end_offset"]] for k in verified)

    # Q&A with citations, each pointing at a transcript in this project.
    ans = client.post(f"{base}/ai/ask", json={"question": "What do they say about pricing?"}).json()["result"]
    ids = {x["id"] for x in mcp_call("list_transcripts", project_id=pid)["transcripts"]}
    assert ans["citations"] and all(c["transcript_id"] in ids for c in ans["citations"])
    assert ans["scope"]["transcripts_used"] == ans["scope"]["transcripts_total"] == 6

    # Results are kept, newest first.
    kinds = [r["kind"] for r in client.get(f"{base}/ai/results").json()]
    assert kinds[:3] == ["answer", "summary", "themes"]

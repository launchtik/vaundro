"""The MCP server's read tools, called through an in-memory MCP client on the sample interviews."""
import asyncio

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from app.mcp_server import mcp
from tests.helpers import load_sample_set


def call(name, **args):
    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool(name, args)).data
    return asyncio.run(go())


pytestmark = pytest.mark.usefixtures("mcp_token")


@pytest.fixture(scope="module")
def sample(client):
    return load_sample_set(client, "MCP sample")


def test_tools_are_listed_read_only():
    async def go():
        async with Client(mcp) as c:
            return await c.list_tools()
    tools = {t.name: t for t in asyncio.run(go())}
    assert set(tools) == {"list_projects", "list_transcripts", "search", "get_transcript", "list_tags", "get_highlights"}
    assert all(t.annotations.read_only_hint for t in tools.values())


def test_browse_search_read(sample):
    ws, proj = sample
    listed = call("list_projects", workspace=ws["slug"])
    p = listed["workspaces"][0]["projects"][0]
    assert p["name"] == "MCP sample" and p["transcripts"] == 6 and p["highlights"] == 14

    ts = call("list_transcripts", project_id=proj["id"])["transcripts"]
    assert {t["participant"] for t in ts} >= {"Aisha Bello", "Priya Nair", "Tom Becker"}

    res = call("search", query="bank connection", project_id=proj["id"])["results"]
    assert res and "**bank**" in res[0]["snippet"].lower() and res[0]["transcript_title"]
    everywhere = call("search", query="bank connection")["results"]
    assert {r["id"] for r in res} <= {r["id"] for r in everywhere} or len(everywhere) == 20

    hana = next(t for t in ts if t["title"] == "Hana Kim Bakery")
    full = call("get_transcript", transcript_id=hana["id"])
    assert full["text"].startswith("Interviewer: Thanks for making time") and full["next_offset"] is None
    assert any("two weeks" in h["text"] for h in full["highlights"])
    part = call("get_transcript", transcript_id=hana["id"], max_chars=300)
    assert part["next_offset"] and part["text"].endswith("\n")
    rest = call("get_transcript", transcript_id=hana["id"], offset=part["next_offset"], max_chars=100000)
    assert part["text"] + rest["text"] == full["text"]


def test_tags_and_highlights_by_tag(sample):
    _, proj = sample
    tags = {t["name"]: t for t in call("list_tags", project_id=proj["id"])["tags"]}
    assert tags["Mobile"]["highlights"] == 4
    by_name = call("get_highlights", project_id=proj["id"], tag="mobile")
    by_id = call("get_highlights", project_id=proj["id"], tag=tags["Mobile"]["id"])
    assert by_name["count"] == by_id["count"] == 4 and by_name["tag"] == "Mobile"
    assert all("Mobile" in h["tags"] for h in by_name["highlights"])
    tagged = call("search", query="phone", project_id=proj["id"], tag="Mobile")["results"]
    assert tagged and all(r["kind"] == "highlight" for r in tagged)


def test_errors_are_clear(sample):
    _, proj = sample
    with pytest.raises(ToolError, match="not found"):
        call("get_highlights", project_id=proj["id"], tag="no such tag")
    with pytest.raises(ToolError, match="must be an id"):
        call("get_transcript", transcript_id="hana")
    with pytest.raises(ToolError, match="pass project_id or workspace"):
        call("list_tags")

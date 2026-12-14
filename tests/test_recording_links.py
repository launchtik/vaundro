"""Recording links: an interview's link to the team's own copy of its recording, and "Play at 12:34" on quotes."""
import asyncio
import csv
import io
import json
import zipfile

import pytest
from fastmcp import Client
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.mcp_server import mcp
from app.recording import BadRecordingUrl, clean_url, host_label, play_link
from tests.helpers import api_token, make_project

VTT = """WEBVTT

00:00:05.000 --> 00:00:09.000
<v Interviewer>How do you send invoices today?

00:01:14.500 --> 00:01:20.000
<v Mina>I copy last month's invoice and change the dates by hand.
"""


# --- the address --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw", [
    "javascript:alert(1)", "JavaScript:alert(1)", "data:text/html,<b>x</b>", "file:///etc/passwd",
    "ftp://example.com/a.mp4", "vbscript:msgbox", "//example.com/a.mp4", "example.com/video", "https://",
    "https:///path", "https://user:pass@example.com/a.mp4", "https://user@example.com/a.mp4",
    "https://exa mple.com/a.mp4", "https://example.com/a\n.mp4", "https://example.com:port/a",
    "https://example.com/" + "a" * 2000,
])
def test_only_plain_web_addresses_are_accepted(raw):
    with pytest.raises(BadRecordingUrl):
        clean_url(raw)


def test_clean_url_keeps_the_address():
    assert clean_url("  https://youtu.be/abc?si=x  ") == "https://youtu.be/abc?si=x"
    assert clean_url("HTTPS://Example.com/Talk.MP4") == "https://Example.com/Talk.MP4"
    assert clean_url("http://nas.local:8096/web/index.html#!/details?id=1") == \
        "http://nas.local:8096/web/index.html#!/details?id=1"
    assert clean_url("") is None and clean_url("   ") is None and clean_url(None) is None


@pytest.mark.parametrize("url, ms, href, jumps", [
    ("https://www.youtube.com/watch?v=abc", 74_500, "https://www.youtube.com/watch?v=abc&t=74", True),
    ("https://www.youtube.com/watch?v=abc&t=10s", 74_500, "https://www.youtube.com/watch?v=abc&t=74", True),
    ("https://youtu.be/abc?si=xyz", 3_723_000, "https://youtu.be/abc?si=xyz&t=3723", True),
    ("https://www.youtube.com/embed/abc", 74_500, "https://www.youtube.com/embed/abc?start=74", True),
    ("https://www.youtube.com/shorts/abc", 2_000, "https://www.youtube.com/shorts/abc?t=2", True),
    ("https://vimeo.com/81400335", 62_000, "https://vimeo.com/81400335#t=62s", True),
    ("https://vimeo.com/81400335/ab12cd", 62_000, "https://vimeo.com/81400335/ab12cd#t=62s", True),
    ("https://www.loom.com/share/0f1e2d", 80_000, "https://www.loom.com/share/0f1e2d?t=80", True),
    ("https://bucket.s3.amazonaws.com/calls/mina.mp4?X-Amz-Signature=abc", 74_500,
     "https://bucket.s3.amazonaws.com/calls/mina.mp4?X-Amz-Signature=abc#t=74", True),
    ("https://files.example.org/mina.m4a#t=3", 0, "https://files.example.org/mina.m4a#t=0", True),
    ("https://drive.google.com/file/d/abc/view", 74_500, "https://drive.google.com/file/d/abc/view", False),
    ("https://us06web.zoom.us/rec/share/abc", 74_500, "https://us06web.zoom.us/rec/share/abc", False),
    ("https://www.youtube.com/@channel", 74_500, "https://www.youtube.com/@channel", False),
])
def test_play_link_jumps_where_the_host_allows(url, ms, href, jumps):
    link = play_link(url, ms)
    assert (link.href, link.jumps) == (href, jumps)


def test_no_play_link_without_a_link_or_a_time():
    assert play_link(None, 1000) is None
    assert play_link("https://youtu.be/abc", None) is None
    assert host_label("https://www.youtube.com/watch?v=abc") == "youtube.com"


def test_database_refuses_other_schemes(client):
    _, proj = make_project(client, "Recording check")
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "x", "body": "A: hi"}).json()
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(text("UPDATE transcripts SET recording_url = 'javascript:alert(1)' WHERE id = :id"), {"id": t["id"]})
        db.commit()


# --- API ----------------------------------------------------------------------------------------------------

def _interview(client, name="Recording links", url=None):
    ws, proj = make_project(client, name)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload",
                    files={"file": ("mina.vtt", VTT.encode(), "text/vtt")}).json()
    start = t["body"].index("I copy")
    h = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": start, "end_offset": start + 30}).json()
    assert h["start_ms"] == 74_500
    if url:
        r = client.patch(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}", json={"recording_url": url})
        assert r.status_code == 200, r.text
    return ws, proj, t, h


def test_api_sets_shows_and_removes_the_link(client):
    ws, proj, t, h = _interview(client)
    base = f"/api/v1/projects/{proj['id']}"
    assert client.get(f"{base}/transcripts/{t['id']}").json()["recording_url"] is None
    assert client.get(f"{base}/highlights").json()[0]["recording_link"] is None

    r = client.patch(f"{base}/transcripts/{t['id']}", json={"recording_url": "javascript:alert(1)"})
    assert r.status_code == 422
    r = client.patch(f"{base}/transcripts/{t['id']}", json={"recording_url": "https://youtu.be/mina"})
    assert r.json()["recording_url"] == "https://youtu.be/mina"
    assert client.get(f"{base}/transcripts").json()[0]["recording_url"] == "https://youtu.be/mina"
    hl = client.get(f"{base}/highlights").json()[0]
    assert hl["recording_link"] == "https://youtu.be/mina?t=74"

    # Editing other details leaves the link alone; null removes it.
    client.patch(f"{base}/transcripts/{t['id']}", json={"participant": "Mina"})
    assert client.get(f"{base}/transcripts/{t['id']}").json()["recording_url"] == "https://youtu.be/mina"
    client.patch(f"{base}/transcripts/{t['id']}", json={"recording_url": None})
    assert client.get(f"{base}/transcripts/{t['id']}").json()["recording_url"] is None


def test_api_paste_takes_a_link(client):
    _, proj = make_project(client, "Paste with link")
    base = f"/api/v1/projects/{proj['id']}/transcripts"
    r = client.post(base, json={"title": "Call", "body": "A: hi", "recording_url": "https://vimeo.com/1"})
    assert r.status_code == 201 and r.json()["recording_url"] == "https://vimeo.com/1"
    r = client.post(base, json={"title": "Call", "body": "A: hi", "recording_url": "data:text/html,x"})
    assert r.status_code == 422


def test_read_token_cannot_set_the_link(app, client):
    from fastapi.testclient import TestClient
    from tests.conftest import MAIN_EMAIL
    _, proj, t, _ = _interview(client, "Read token")
    c = TestClient(app, headers={"authorization": f"Bearer {api_token(MAIN_EMAIL, 'read', 'rec')}"})
    r = c.patch(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}", json={"recording_url": "https://youtu.be/x"})
    assert r.status_code == 403


# --- web ----------------------------------------------------------------------------------------------------

def _add_member(owner, ws, email, role):
    r = owner.post(f"/w/{ws['slug']}/members/invite", data={"email": email, "role": role}, follow_redirects=False)
    assert r.status_code == 303, r.text


def test_editor_sets_the_link_on_the_interview_page(client):
    ws, proj, t, h = _interview(client, "Web link")
    page = f"/p/{proj['id']}/t/{t['id']}"
    form = {"title": "Call with Mina", "participant": "", "interview_date": ""}

    r = client.post(f"{page}/edit", data={**form, "recording_url": "javascript:alert(1)"}, follow_redirects=True)
    assert "Not saved." in r.text and 'href="javascript' not in r.text
    saved = client.get(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}").json()
    assert saved["recording_url"] is None and saved["title"] != "Call with Mina"

    r = client.post(f"{page}/edit", data={**form, "recording_url": "https://vimeo.com/81400335"}, follow_redirects=True)
    assert "Saved." in r.text
    assert 'href="https://vimeo.com/81400335#t=74s" target="_blank" rel="noopener noreferrer">Play at 1:14</a>' in r.text
    assert "Recording on vimeo.com" in r.text

    # A host that can't start at a time: open it, and show the time to go to.
    client.post(f"{page}/edit", data={**form, "recording_url": "https://drive.google.com/file/d/abc/view"})
    html = client.get(page).text
    assert ">Open recording</a> <span class=\"muted\">and go to 1:14</span>" in html
    assert ">Play at" not in html

    # Project and workspace highlight lists carry it too.
    assert "and go to 1:14" in client.get(f"/p/{proj['id']}/highlights").text
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "manual invoices"}).json()
    client.put(f"/api/v1/projects/{proj['id']}/highlights/{h['id']}/tags/{tag['id']}")
    assert "and go to 1:14" in client.get(f"/w/{ws['slug']}/highlights?tag={tag['id']}").text

    # An empty field removes it; a form without the field leaves it alone.
    client.post(f"{page}/edit", data={**form, "recording_url": "https://youtu.be/mina"})
    client.post(f"{page}/edit", data=form)
    assert "https://youtu.be/mina?t=74" in client.get(page).text
    client.post(f"{page}/edit", data={**form, "recording_url": ""})
    html = client.get(page).text
    assert ">Play at" not in html and ">Open recording" not in html


def test_viewer_sees_the_link_but_cannot_change_it(client, new_client):
    ws, proj, t, _ = _interview(client, "Viewer link", url="https://www.loom.com/share/abc")
    viewer, outsider = new_client(), new_client()
    _add_member(client, ws, viewer.email, "viewer")
    page = f"/p/{proj['id']}/t/{t['id']}"

    html = viewer.get(page).text
    assert 'href="https://www.loom.com/share/abc?t=74"' in html
    assert 'name="recording_url"' not in html  # no edit form for viewers
    r = viewer.post(f"{page}/edit", data={"title": "x", "recording_url": "https://evil.example/x"})
    assert r.status_code == 403
    assert outsider.get(page).status_code == 404
    assert outsider.post(f"{page}/edit", data={"title": "x", "recording_url": "https://evil.example/x"}).status_code == 404
    assert client.get(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}").json()["recording_url"] == \
        "https://www.loom.com/share/abc"


def test_link_is_escaped_in_the_page(client):
    _, proj, t, _ = _interview(client, "Escaping", url='https://example.com/a.mp4?q="><script>alert(1)</script>')
    html = client.get(f"/p/{proj['id']}/t/{t['id']}").text
    assert "<script>alert(1)" not in html
    assert "&#34;&gt;&lt;script&gt;" in html or "&quot;&gt;&lt;script&gt;" in html


# --- export and MCP -----------------------------------------------------------------------------------------

def test_export_includes_the_link(client):
    ws, proj, t, h = _interview(client, "Export link", url="https://youtu.be/mina")
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/w/{ws['slug']}/export").content))
    folder = next(n for n in z.namelist() if n.endswith("project.json")).rsplit("/", 1)[0]
    data = json.loads(z.read(f"{folder}/project.json"))
    assert data["transcripts"][0]["recording_url"] == "https://youtu.be/mina"
    assert data["highlights"][0]["recording_link"] == "https://youtu.be/mina?t=74"
    rows = list(csv.DictReader(io.StringIO(z.read(f"{folder}/highlights.csv").decode("utf-8-sig"))))
    assert rows[0]["recording_link"] == "https://youtu.be/mina?t=74"
    assert "recording_url" in z.read("README.txt").decode()


def test_mcp_returns_the_link(client, mcp_token):
    _, proj, t, _ = _interview(client, "MCP link", url="https://vimeo.com/5")

    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool("get_transcript", {"transcript_id": t["id"]})).data
    out = asyncio.run(go())
    assert out["recording_url"] == "https://vimeo.com/5"
    assert out["highlights"][0]["recording_link"] == "https://vimeo.com/5#t=74s"


def test_ai_quotes_get_the_link(client):
    import uuid

    from app.models import AIResult
    _, proj, t, _ = _interview(client, "AI quotes", url="https://vimeo.com/7")
    quote = {"quote": "I copy last month's invoice", "verified": True, "start_offset": 0, "end_offset": 5,
             "start_ms": 74_500}
    with SessionLocal() as db:
        db.add(AIResult(project_id=uuid.UUID(proj["id"]), transcript_id=uuid.UUID(t["id"]), kind="summary",
                        result={"summary": "Invoices by hand.", "key_points": [{"point": "Manual", **quote}]},
                        provider="fake", model="fake"))
        db.add(AIResult(project_id=uuid.UUID(proj["id"]), kind="answer", question="How?",
                        result={"question": "How?", "answer": "By hand [1].",
                                "scope": {"transcripts_used": 1, "transcripts_total": 1},
                                "citations": [{"n": 1, "transcript_id": t["id"], "transcript_title": "Mina",
                                               "participant": None, **quote},
                                              {"n": 2, "transcript_id": t["id"], "transcript_title": "Mina",
                                               "participant": None, **quote, "verified": False}]},
                        provider="fake", model="fake"))
        db.commit()
    assert client.get(f"/p/{proj['id']}/t/{t['id']}").text.count('href="https://vimeo.com/7#t=74s"') == 2  # card + summary
    # The verified citation gets it; the one not found word for word doesn't.
    assert client.get(f"/p/{proj['id']}/ai").text.count('href="https://vimeo.com/7#t=74s"') == 1

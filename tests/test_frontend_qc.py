"""Front-end fixes from the launch QC: what the browser scripts send and the stylesheet rules they rely on.
The scripts themselves were checked in Chromium; these tests pin the parts that can be read from Python."""
import html
import re

BODY = "Ana: I love it 😊🎉 honestly, the export is slow. 👨‍👩‍👧 family 👍🏽\nSam: 배송비가 문제예요 🚚. café naïve résumé."


def _transcript(client, body=BODY, name="Emoji Team"):
    ws_url = client.post("/workspaces", data={"name": name}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    t_url = client.post(f"{p_url}/transcripts/paste", follow_redirects=False,
                        data={"title": "Chat export", "body": body}).headers["location"]
    return ws_url, p_url, t_url.split("?")[0]


def test_highlight_offsets_after_emoji_are_characters(client):
    """The page's text nodes add up to the body, and the server counts characters (code points), not the
    browser's UTF-16 units: transcript.js turns its offsets into characters before it sends them."""
    _, _, t_url = _transcript(client)
    page = client.get(t_url).text
    shown = re.search(r'<div id="body"[^>]*>(.*?)</div>', page, re.S).group(1)
    assert html.unescape(re.sub(r"<[^>]+>", "", shown)) == BODY
    for words in ("the export is slow", "family", "배송비가 문제예요", "café naïve résumé"):
        s = BODY.index(words)
        r = client.post(f"{t_url}/highlights", json={"start": s, "end": s + len(words)})
        assert r.status_code == 201, r.text
        assert f">{words}</blockquote>" in re.sub(r"\s+</blockquote>", "</blockquote>", client.get(t_url).text)
    js = client.get("/static/transcript.js").text
    assert "const chars = (text, n) => [...text.slice(0, n)].length;" in js
    assert "start: chars(text, sel.start), end: chars(text, sel.end)" in js


def test_save_highlight_runs_once_and_says_when_signed_out(client):
    js = client.get("/static/transcript.js").text
    assert "if (!sel || save.disabled) return;" in js and "save.disabled = true" in js
    assert 'res.status === 401 || (res.redirected && new URL(res.url).pathname === "/login")' in js
    assert '"/login?next=" + encodeURIComponent(location.pathname)' in js

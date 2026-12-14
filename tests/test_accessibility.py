"""Page structure that keyboard and screen-reader users rely on. The full review is docs/accessibility.md."""
import re


def _study(client):
    ws_url = client.post("/workspaces", data={"name": "A11y Team"}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    t_url = client.post(f"{p_url}/transcripts/paste", follow_redirects=False,
                        data={"title": "Call", "body": "Ana: The export is slow every Monday."}).headers["location"]
    return ws_url, p_url, t_url


def test_skip_link_landmarks_and_named_navigation(client):
    ws_url, p_url, t_url = _study(client)
    for url in (ws_url, p_url, t_url, f"{p_url}/highlights", f"{ws_url}/members"):
        page = client.get(url).text
        assert page.index('class="skip" href="#main"') < page.index('<header')
        assert '<main id="main" tabindex="-1">' in page
        navs = re.findall(r"<nav\b[^>]*>", page)
        assert navs and all("aria-label=" in n for n in navs), navs
        assert len(re.findall(r"<h1\b", page)) == 1, url


def test_transcript_has_a_keyboard_way_to_highlight(client):
    ws_url, p_url, t_url = _study(client)
    page = client.get(t_url).text
    assert '<label for="type-hl-words">Words from the transcript</label>' in page
    assert 'id="type-hl-words"' in page and 'aria-live="polite"' in page
    assert 'role="dialog" aria-label="New highlight"' in page
    js = client.get("/static/transcript.js").text
    assert 'setAttribute("aria-pressed"' in js and "returnTo" in js


def test_empty_table_headers_are_named(client):
    ws_url, _, _ = _study(client)
    page = client.get(f"{ws_url}/members").text
    assert "<th></th>" not in page


def test_highlights_page_ignores_a_bad_tag_value(client):
    _, p_url, _ = _study(client)
    r = client.get(f"{p_url}/highlights?tag=not-a-uuid")
    assert r.status_code == 200

import re

from app.models import Highlight, Transcript
from app.web import render_body
from tests.helpers import make_project


def _text_of(html: str) -> str:
    import html as h
    return h.unescape(re.sub(r"<[^>]+>", "", html))


def test_render_body_text_nodes_equal_body():
    t = Transcript(body="Kim: I <3 search & tags.\nInterviewer: Why?",
                   segments=[{"offset": 0, "length": 24, "speaker": "Kim", "start_ms": 1000},
                             {"offset": 25, "length": 17, "speaker": "Interviewer", "start_ms": 61000}])
    hs = [Highlight(id="a", start_offset=5, end_offset=15), Highlight(id="b", start_offset=10, end_offset=30)]
    html = str(render_body(t, hs))
    assert _text_of(html) == t.body
    assert 'data-ts="1:01"' in html and 'data-h="a b"' in html and "&lt;3" in html


def test_web_flow(client):
    r = client.post("/workspaces", data={"name": "Web Team"}, follow_redirects=False)
    assert r.status_code == 303
    ws_url = r.headers["location"]
    assert client.get(ws_url).status_code == 200

    r = client.post(f"{ws_url}/projects", data={"name": "Pricing study"}, follow_redirects=False)
    p_url = r.headers["location"]
    pid = p_url.rsplit("/", 1)[1]
    assert "Upload transcripts" in client.get(p_url).text

    r = client.post(f"{p_url}/transcripts/paste", follow_redirects=False,
                    data={"title": "Call with Ines", "body": "Interviewer: Price?\nInes: Too <b>expensive</b> for us."})
    t_url = r.headers["location"]
    page = client.get(t_url).text
    assert "Too &lt;b&gt;expensive&lt;/b&gt;" in page and "<b>expensive" not in page

    tid = t_url.rsplit("/", 1)[1]
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()["body"]
    s = body.index("Too")
    r = client.post(f"{t_url}/highlights", json={"start": s, "end": len(body), "note": "price", "new_tags": ["Pricing", "pricing"]})
    assert r.status_code == 201, r.text
    hid = r.json()["id"]
    hl = client.get(f"/api/v1/projects/{pid}/highlights").json()[0]
    assert [t["name"] for t in hl["tags"]] == ["Pricing"]

    client.post(f"/p/{pid}/h/{hid}/tag", data={"name": "Budget"})
    client.post(f"/p/{pid}/h/{hid}/note", data={"note": "very clear"})
    page = client.get(f"/p/{pid}/highlights").text
    assert "Budget" in page and "very clear" in page

    results = client.get(f"/p/{pid}/search", params={"q": "expensive"}).text
    assert "<mark>expensive</mark>" in results
    assert "Call with Ines" in client.get(f"{ws_url}/search", params={"q": "expensive"}).text

    up = client.post(f"{p_url}/transcripts/upload", files=[
        ("files", ("ok.txt", b"Interviewer: Hi\nBo: Hello", "text/plain")),
        ("files", ("bad.pdf", b"%PDF", "application/pdf"))])
    assert "bad.pdf" in up.text and "not supported" in up.text

    imp = client.post(f"{p_url}/import", files={"file": ("h.csv", b"Highlight,Tags\nToo <b>expensive</b>,Pricing\n")},
                      data={"dry_run": "1"})
    assert "Import preview" in imp.text and "placed in a transcript" in imp.text
    bad = client.post(f"{p_url}/import", files={"file": ("h.csv", b"Zitat\nx\n")})
    assert "find the highlight text column" in bad.text and "Zitat" in bad.text and '{"text"' not in bad.text
    fixed = client.post(f"{p_url}/import", files={"file": ("h.csv", b"Zitat\nx\n")}, data={"map_text": "Zitat"})
    assert "Import done" in fixed.text

    r = client.post(f"/p/{pid}/h/{hid}/delete", follow_redirects=False)
    assert r.headers["location"].startswith(t_url)
    assert client.post(f"/p/{pid}/delete", data={"confirm": "nope"}, follow_redirects=False).headers["location"].startswith(p_url)
    assert client.post(f"/p/{pid}/delete", data={"confirm": "Pricing study"}, follow_redirects=False).headers["location"].startswith(ws_url)


def test_open_redirect_blocked(client):
    ws, proj = make_project(client)
    r = client.post(f"/w/{ws['slug']}/tags?next=//evil.example", data={"name": "x"}, follow_redirects=False)
    assert r.headers["location"] == f"/w/{ws['slug']}"


def test_static_and_404(client):
    assert client.get("/static/transcript.js").status_code == 200
    assert client.get("/w/does-not-exist").status_code == 404
    # a browser gets a page; the API keeps its JSON answer
    r = client.get("/no-such-page", headers={"accept": "text/html,application/xhtml+xml"})
    assert r.status_code == 404 and "text/html" in r.headers["content-type"] and "Page not found" in r.text
    r = client.get("/w/does-not-exist", headers={"accept": "text/html"})
    assert r.status_code == 404 and "Page not found" in r.text
    r = client.get("/api/v1/workspaces/00000000-0000-0000-0000-000000000000", headers={"accept": "text/html"})
    assert r.status_code == 404 and r.json()["detail"]
    assert client.get("/no-such-page").json() == {"detail": "Not Found"}


def test_interview_page_leads_with_highlights(client):
    ws_url = client.post("/workspaces", data={"name": "Lead Team"}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    pid = p_url.rsplit("/", 1)[1]
    t_url = client.post(f"{p_url}/transcripts/paste", follow_redirects=False,
                        data={"title": "Call", "body": "Ana: The export is slow every Monday."}).headers["location"]
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{t_url.rsplit('/', 1)[1]}").json()["body"]
    s = body.index("The export")
    client.post(f"{t_url}/highlights", json={"start": s, "end": len(body), "new_tags": ["Speed"]})
    page = client.get(t_url).text
    # highlights come first in the page, the transcript after them in its own panel
    assert page.index('class="hl-card"') < page.index('id="body"')
    assert '<aside class="reader"' in page and "highlight-focus.js" in page
    assert client.get("/static/highlight-focus.js").status_code == 200


def test_workspaces_page_shows_each_workspace(client):
    for name in ("Alpha Team", "Beta Team"):
        ws_url = client.post("/workspaces", data={"name": name}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": "Onboarding study"}, follow_redirects=False).headers["location"]
    client.post(f"{p_url}/transcripts/paste", data={"title": "Call", "body": "Bo: Hi"})
    page = client.get("/?all=1").text
    assert page.count('class="ws-sheet"') >= 2 and "Alpha Team" in page and "Beta Team" in page
    assert "Onboarding study" in page and "Interviews" in page and "Last activity" in page and "(you)" in page


def test_static_files_carry_a_content_version(client):
    # Each deploy must change the stylesheet and script addresses, or a cache (Cloudflare, the browser) keeps
    # serving the old files and new pages show up unstyled.
    import hashlib, pathlib, re
    html = client.get("/login").text
    for name in ("style.css", "theme.css", "drop.js", "sheet.js"):
        v = hashlib.sha1((pathlib.Path("app/static") / name).read_bytes()).hexdigest()[:10]
        assert f"/static/{name}?v={v}" in html
    assert not re.search(r'(href|src)="/static/[\w.-]+"', html)


def test_workspace_lists_shared_tags_first_and_links_to_their_highlights(client):
    ws_url = client.post("/workspaces", data={"name": "Tag Team"}, follow_redirects=False).headers["location"]
    slug = ws_url.rsplit("/", 1)[1]
    urls = []
    for name, quote in (("Study A", "Ana: Exports are slow."), ("Study B", "Bo: Exports time out.")):
        p_url = client.post(f"{ws_url}/projects", data={"name": name}, follow_redirects=False).headers["location"]
        t_url = client.post(f"{p_url}/transcripts/paste", follow_redirects=False,
                            data={"title": f"Call {name}", "body": quote}).headers["location"]
        urls.append((p_url, t_url))
    client.post(f"{ws_url}/tags", data={"name": "Zeta shared"})
    pa = urls[0][0]
    client.post(f"{ws_url}/tags?next={pa}", data={"name": "Alpha local", "project_id": pa.rsplit("/", 1)[1]})
    for p_url, t_url in urls:
        pid, tid = p_url.rsplit("/", 1)[1], t_url.rsplit("/", 1)[1]
        body = client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()["body"]
        r = client.post(f"{t_url}/highlights", json={"start": body.index("Exports"), "end": len(body), "new_tags": ["Zeta shared"]})
        assert r.status_code == 201, r.text

    home = client.get(ws_url).text
    assert "<h2>Tags</h2>" in home and "New shared tag" in home
    # shared tags come before project tags, even when a project tag sorts first by name
    assert home.index("Zeta shared") < home.index("Alpha local")
    shared_link = home[home.rindex("href=", 0, home.index("Zeta shared")):home.index("Zeta shared")]
    assert f"/w/{slug}/highlights?tag=" in shared_link
    assert f"{pa}/highlights?tag=" in home  # a project tag goes to its project's highlights

    tag_id = shared_link.split("tag=")[1].split('"')[0]
    page = client.get(f"/w/{slug}/highlights?tag={tag_id}").text
    assert "Exports are slow." in page and "Exports time out." in page
    assert "Study A" in page and "Study B" in page
    # project page: shared tag first there too, and tags are still edited there
    proj = client.get(pa).text
    assert proj.index("Zeta shared") < proj.index("Alpha local")
    assert "Edit tags" in proj and "/delete?next=" in proj
    assert client.get(f"/w/{slug}/highlights?tag=00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get(f"/w/{slug}/highlights?tag=nope").status_code == 404


def test_cards_open_from_anywhere(client):
    """Workspace cards on the home page and project cards on a workspace page open from anywhere on the card:
    their main link carries .card-link, which the stylesheet stretches over the card."""
    ws_url = client.post("/workspaces", data={"name": "Card Team"}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": "Card study"}, follow_redirects=False).headers["location"]
    home = client.get("/").text
    assert re.search(rf'<a href="{ws_url}" class="ws-name card-link">Card Team</a>', home)
    page = client.get(ws_url).text
    assert re.search(rf'<a href="{p_url}" class="card-link"><strong>Card study</strong></a>', page)
    css = client.get("/static/style.css").text
    assert ".card-link::after" in css and "inset: 0" in css

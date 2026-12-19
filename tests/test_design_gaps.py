"""Design and usability gaps from the December design sweep: wording, counts, sort order, colours and where a
page lands. The look itself (select.js, the CSS) was checked in Chromium; these pin what the server sends."""
import re

from sqlalchemy import insert, select

from app import services
from app.ai import providers
from app.ai.providers import FakeProvider
from app.db import SessionLocal
from app.models import Highlight, Tag

CSV_ONE = b"Highlight,Tags\nThe export is too slow,Export\n"


def _ws_project(client, ws_name, project="Study", description=""):
    ws_url = client.post("/workspaces", data={"name": ws_name}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": project, "description": description},
                        follow_redirects=False).headers["location"]
    return ws_url, p_url


def _paste(client, p_url, title="Call", body="Ana: the export is too slow.\nMe: thanks."):
    return client.post(f"{p_url}/transcripts/paste", data={"title": title, "body": body},
                       follow_redirects=False).headers["location"].split("?")[0]


def test_one_of_a_thing_reads_singular(client):
    ws_url, p_url = _ws_project(client, "Plural team")
    t_url = _paste(client, p_url)
    body = "Ana: the export is too slow.\nMe: thanks."
    s = body.index("the export")
    assert client.post(f"{t_url}/highlights", json={"start": s, "end": s + 10}).status_code == 201
    page = client.get(ws_url).text
    assert "<b>1</b> interview<" in page and "<b>1</b> highlight<" in page and "<b>1</b> participant<" in page
    assert "1</b> interviews" not in page and "1</b> highlights" not in page

    imp = client.post(f"{p_url}/import", files={"file": ("h.csv", CSV_ONE)}, data={"dry_run": "1"}).text
    assert "<strong>1</strong> row</li>" in imp and "<strong>1</strong> highlight would be added" in imp
    assert re.search(r"<button>\s*Import 1 highlight\s*</button>", imp)

    providers.set_provider_override(lambda db, ws: FakeProvider())
    try:
        pid = p_url.rsplit("/", 1)[1]
        r = client.post(f"/p/{pid}/ai/themes", follow_redirects=True)
        assert "From 1 highlight ·" in r.text
    finally:
        providers.set_provider_override(None)


def test_import_preview_with_nothing_new_offers_no_import(client):
    _, p_url = _ws_project(client, "Dupes team")
    client.post(f"{p_url}/import", files={"file": ("h.csv", CSV_ONE)})  # imported once
    again = client.post(f"{p_url}/import", files={"file": ("h.csv", CSV_ONE)}, data={"dry_run": "1"}).text
    assert "<strong>0</strong> highlights would be added" in again
    assert "Nothing new would be added" in again and "already in the project" in again
    assert "Import 0" not in again and 'name="carried"' not in again


def test_import_error_is_plain_language(client):
    _, p_url = _ws_project(client, "Bad columns team")
    page = client.post(f"{p_url}/import", files={"file": ("h.csv", b"foo,bar\n1,2\n")}).text
    msg = re.search(r'<p class="error">(.*?)</p>', page, re.S).group(1)
    assert msg.startswith("Couldn&#39;t find the highlight text column") or msg.startswith("Couldn't find")
    assert "foo, bar" in msg and "{" not in msg and "mapping" not in msg
    # a column name that isn't in the file
    page = client.post(f"{p_url}/import", files={"file": ("h.csv", b"foo,bar\n1,2\n")}, data={"map_text": "Quote"}).text
    msg = re.search(r'<p class="error">(.*?)</p>', page, re.S).group(1)
    assert msg.startswith("This file has no column called") and "Quote" in msg and "mapping for" not in msg
    # the API keeps its own wording
    from app.importers.dovetail_csv import CsvImportError, detect_mapping
    try:
        detect_mapping(["foo"])
    except CsvImportError as e:
        assert str(e).startswith("could not find the highlight text column") and '{"text"' in str(e)


def test_renaming_a_tag_keeps_the_theme_colour(client):
    ws_url, p_url = _ws_project(client, "Colour team")
    pid = p_url.rsplit("/", 1)[1]
    client.post(f"{ws_url}/tags", data={"name": "Pricing", "project_id": pid})
    with SessionLocal() as db:
        tag = db.scalar(select(Tag).where(Tag.name == "Pricing", Tag.project_id == pid))
        tid = tag.id
    page = client.get(p_url).text
    assert re.search(r'name="color-[^"]+" value="default" form="tag-edits" data-was="default" checked', page)
    # An older Edit tags form posted the colour well's value: the default must not be saved as the tag's own colour
    client.post(f"{ws_url}/tags/{tid}/edit", data={"name": "Pricing and plans", "color": "#1A43D4"})
    with SessionLocal() as db:
        tag = db.get(Tag, tid)
        assert tag.name == "Pricing and plans" and tag.color is None
    client.post(f"{ws_url}/tags/{tid}/edit", data={"name": "Pricing and plans", "color": "#cc3300"})
    with SessionLocal() as db:
        assert db.get(Tag, tid).color == "#cc3300"
    # once it has its own colour, choosing the cobalt is a real change
    client.post(f"{ws_url}/tags/{tid}/edit", data={"name": "Pricing and plans", "color": "#1a43d4"})
    with SessionLocal() as db:
        assert db.get(Tag, tid).color == "#1a43d4"


def test_tags_sort_with_numbers_in_number_order(client):
    assert sorted(["Tag 10", "tag 2", "Tag 1", "Tag 11", "Beta"], key=services.natural_key) == \
        ["Beta", "Tag 1", "tag 2", "Tag 10", "Tag 11"]
    ws_url, p_url = _ws_project(client, "Sort team")
    pid = p_url.rsplit("/", 1)[1]
    for n in (10, 2, 11, 1):
        client.post(f"{ws_url}/tags", data={"name": f"Tag number {n}", "project_id": pid})
    client.post(f"{ws_url}/tags", data={"name": "Shared 3"})
    page = client.get(p_url).text
    side = page[page.index('<aside class="side-col">'):]
    order = [m for m in re.findall(r"(Shared 3|Tag number \d+)", side)][:5]
    assert order == ["Shared 3", "Tag number 1", "Tag number 2", "Tag number 10", "Tag number 11"]
    ws = client.get("/api/v1/workspaces").json()
    ws_id = next(w["id"] for w in ws if ws_url.endswith(w["slug"]))
    names = [t["name"] for t in client.get(f"/api/v1/workspaces/{ws_id}/tags").json()]
    assert names == ["Shared 3", "Tag number 1", "Tag number 2", "Tag number 10", "Tag number 11"]


def test_workspace_highlights_say_how_many_show(client):
    ws_url, p_url = _ws_project(client, "Many team")
    pid = p_url.rsplit("/", 1)[1]
    with SessionLocal() as db:
        db.execute(insert(Highlight), [{"project_id": pid, "text": f"Quote {i}", "source": "dovetail_csv"}
                                       for i in range(503)])
        db.commit()
    page = client.get(f"{ws_url}/highlights").text
    assert '<small class="muted">503</small>' in page
    # 100 to a page, with Show more (design calls B); the last page has the rest
    assert "Showing 100 of 503 highlights" in page
    assert page.count('<article class="hl-card">') == 100
    assert client.get(f"{ws_url}/highlights?page=6").text.count('<article class="hl-card">') == 3
    few_ws, _ = _ws_project(client, "Few team")
    few = client.get(f"{few_ws}/highlights").text
    assert '<small class="muted">0</small>' in few and "data-more-count" not in few


def test_ai_answer_opens_at_the_answer(client):
    _, p_url = _ws_project(client, "Answer team")
    _paste(client, p_url)
    pid = p_url.rsplit("/", 1)[1]
    providers.set_provider_override(lambda db, ws: FakeProvider())
    try:
        r = client.post(f"/p/{pid}/ai/ask", data={"question": "Is the export slow?"}, follow_redirects=False)
        loc = r.headers["location"]
        m = re.fullmatch(rf"/p/{pid}/ai\?r=([0-9a-f-]+)#answer-\1", loc)
        assert m, loc
        page = client.get(loc.split("#")[0]).text
        assert f'<article class="answer chat" id="answer-{m.group(1)}">' in page
    finally:
        providers.set_provider_override(None)


def test_ai_page_of_an_empty_project_says_what_is_needed(client):
    _, p_url = _ws_project(client, "Empty AI team")
    page = client.get(f"{p_url}/ai").text
    assert "This project has no interviews yet." in page and "This project has no highlights yet." in page
    assert 'action="' + p_url + '/ai/ask"' not in page and 'action="' + p_url + '/ai/themes"' not in page
    _paste(client, p_url)
    page = client.get(f"{p_url}/ai").text
    assert 'action="' + p_url + '/ai/ask"' in page and "This project has no interviews yet." not in page
    assert 'action="' + p_url + '/ai/themes"' not in page  # still no highlights


def test_workspace_cards_shorten_long_descriptions(client):
    long = "A long description. " * 30
    ws_url, _ = _ws_project(client, "Long desc team", description=long)
    page = client.get(ws_url).text
    assert long.strip() not in page and "A long description. A long description." in page and "…</p>" in page


def test_labels_and_dropdowns(client):
    """Fields that had only a placeholder have a visible label; every page loads the dropdown script."""
    ws_url, p_url = _ws_project(client, "Label team")
    page = client.get(p_url).text
    assert page.count("<label>Interview date <input type=\"date\" name=\"interview_date\"></label>") >= 1
    assert '<label>Project name <input name="name"' in page and "<label>Description <textarea" in page
    assert "/static/select.js?v=" in page
    t_url = _paste(client, p_url)
    page = client.get(t_url).text
    for label in ("Title", "Participant", "Interview date", "Recording link (optional)"):
        assert f"<label>{label} <input" in page, label
    css = client.get("/static/theme.css").text
    assert "input[type=checkbox], input[type=radio] { accent-color: var(--accent); }" in css
    js = client.get("/static/select.js").text
    for bit in ('setAttribute("aria-haspopup", "listbox")', 'setAttribute("role", "listbox")',
                'new Event("change", { bubbles: true })', "aria-activedescendant"):
        assert bit in js, bit

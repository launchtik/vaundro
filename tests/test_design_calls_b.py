"""Design calls B (December): long lists in pages of 100, many tags, Edit tags saved together, the getting-started
guide in the page, phone layouts for the logs, and import columns to choose from. The look was checked in
Chromium; these pin what the server sends."""
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import insert, select

from app.db import SessionLocal
from app.models import Highlight, HighlightTag, Project, Tag, Transcript


def _ws_project(client, ws_name, project="Study"):
    ws_url = client.post("/workspaces", data={"name": ws_name}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": project}, follow_redirects=False).headers["location"]
    return ws_url, p_url


def _pid(p_url):
    return uuid.UUID(p_url.rsplit("/", 1)[1])


def _add_highlights(p_url, n, tag_every=0, tag_name="Pricing"):
    """n imported highlights, newest last (text "Quote i"), every `tag_every`th one tagged."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        p = db.get(Project, _pid(p_url))
        tag = None
        if tag_every:
            tag = Tag(workspace_id=p.workspace_id, project_id=p.id, name=tag_name)
            db.add(tag)
            db.flush()
        rows = [{"id": uuid.uuid4(), "project_id": p.id, "text": f"Quote {i}", "source": "dovetail_csv",
                 "created_at": now - timedelta(seconds=n - i)} for i in range(n)]
        db.execute(insert(Highlight), rows)
        if tag:
            db.execute(insert(HighlightTag), [{"highlight_id": r["id"], "tag_id": tag.id}
                                              for i, r in enumerate(rows) if i % tag_every == 0])
        db.commit()
        return tag.id if tag else None


def _cards(page):
    return re.findall(r'<blockquote>(Quote \d+)</blockquote>', page)


def test_project_highlights_come_100_to_a_page(client):
    _, p_url = _ws_project(client, "Paging team")
    tag_id = _add_highlights(p_url, 230, tag_every=2)
    first = client.get(f"{p_url}/highlights").text
    assert re.search(r"<h1>Highlights <small class=\"muted\">230</small></h1>", first)
    assert _cards(first)[:2] == ["Quote 229", "Quote 228"] and len(_cards(first)) == 100
    assert "Showing 100 of 230 highlights" in first
    more = re.search(r'<a class="button secondary show-more" href="([^"]+)" data-more="highlights">Show 100 more</a>', first)
    assert more and more.group(1) == f"{p_url}/highlights?page=2"
    assert "more.js" in first and "Back to the first page" not in first
    second = client.get(more.group(1)).text
    assert _cards(second)[0] == "Quote 129" and len(_cards(second)) == 100
    assert "Showing 101–200 of 230 highlights" in second and "Back to the first page" in second
    last = client.get(f"{p_url}/highlights?page=3").text
    assert len(_cards(last)) == 30 and _cards(last)[-1] == "Quote 0"
    assert "data-more=" not in last and "more.js" not in last
    # a page past the end shows the last page; nonsense shows the first
    assert _cards(client.get(f"{p_url}/highlights?page=99").text) == _cards(last)
    assert _cards(client.get(f"{p_url}/highlights?page=x").text) == _cards(first)
    # the filter stays on every page, and the count is the filtered one
    tagged = client.get(f"{p_url}/highlights?tag={tag_id}").text
    assert "Showing 100 of 115 highlights" in tagged
    assert f'href="{p_url}/highlights?tag={tag_id}&amp;page=2"' in tagged
    assert "Showing 101–115 of 115" in client.get(f"{p_url}/highlights?tag={tag_id}&page=2").text
    untagged = client.get(f"{p_url}/highlights?untagged=1").text
    assert "Showing 100 of 115" in untagged and "untagged=1&amp;page=2" in untagged


def test_short_lists_show_no_pager(client):
    _, p_url = _ws_project(client, "Short list team")
    _add_highlights(p_url, 3)
    page = client.get(f"{p_url}/highlights").text
    assert len(_cards(page)) == 3 and "data-more-count" not in page and "data-more-nav" not in page and "more.js" not in page


def test_workspace_highlights_page_instead_of_stopping_at_500(client):
    ws_url, p_url = _ws_project(client, "Wide team")
    _add_highlights(p_url, 150)
    page = client.get(f"{ws_url}/highlights").text
    assert "Showing the newest" not in page
    assert len(_cards(page)) == 100 and "Showing 100 of 150 highlights" in page
    assert f'href="{ws_url}/highlights?page=2"' in page
    assert len(_cards(client.get(f"{ws_url}/highlights?page=2").text)) == 50


def test_project_transcripts_come_100_to_a_page(client):
    _, p_url = _ws_project(client, "Many calls team")
    with SessionLocal() as db:
        db.execute(insert(Transcript), [{"project_id": _pid(p_url), "title": f"Call {i:03d}", "body": "Ana: hi.",
                                         "source": "paste"} for i in range(105)])
        db.commit()
    page = client.get(p_url).text
    assert re.search(r"<h2>Transcripts <small class=\"muted\">105</small></h2>", page)
    assert page.count('<tr><td><a href="') == 100 and "Showing 100 of 105 transcripts" in page
    assert f'href="{p_url}?page=2" data-more="transcripts">Show 5 more</a>' in page
    assert client.get(f"{p_url}?page=2").text.count('<tr><td><a href="') == 5


def test_many_tags_wait_behind_more_tags(client):
    _, p_url = _ws_project(client, "Tag wall team")
    with SessionLocal() as db:
        p = db.get(Project, _pid(p_url))
        db.add_all([Tag(workspace_id=p.workspace_id, project_id=p.id, name=f"Theme {i}") for i in range(1, 26)])
        db.commit()
        last = db.scalar(select(Tag).where(Tag.project_id == p.id, Tag.name == "Theme 25"))
    page = client.get(f"{p_url}/highlights").text
    filters = page[page.index('<div class="chips filters">'):page.index("</div>", page.index("</details>"))]
    shown = filters[:filters.index("<details")]
    assert len(re.findall(r'class="chip[ "]', shown)) == 12  # All, Untagged and the first ten, in natural order
    assert ">Theme 10 <small>" in shown and ">Theme 11 <small>" not in shown
    assert '<span class="more-closed">More tags (15)</span>' in filters
    # the tag being filtered by is never hidden
    active = client.get(f"{p_url}/highlights?tag={last.id}").text
    filters = active[active.index('<div class="chips filters">'):]
    shown = filters[:filters.index("<details")]
    assert "chip active" in shown and ">Theme 25 <small>" in shown and "More tags (14)" in active
    # a few tags: no toggle
    _, few = _ws_project(client, "Few tags team")
    assert "more-tags" not in client.get(f"{few}/highlights").text


def _tag_rows(page):
    rows = re.findall(r'name="tag_id" value="([^"]+)" form="tag-edits">\s*<input name="name" value="([^"]*)"', page)
    colors = dict(re.findall(r'name="color-([^"]+)" value="([^"]*)" form="tag-edits" data-was="[^"]*" checked', page))
    return [(i, n, colors[i]) for i, n in rows]


def _save(client, p_url, rows):
    data = {"tag_id": [i for i, _, _ in rows], "name": [n for _, n, _ in rows]}
    data.update({f"color-{i}": c for i, _, c in rows})
    return client.post(f"{p_url}/tags", data=data, follow_redirects=False)


def test_edit_tags_saves_every_row_together(client):
    ws_url, p_url = _ws_project(client, "Tag rows team")
    pid = p_url.rsplit("/", 1)[1]
    for name in ("Alpha", "Beta", "Gamma"):
        client.post(f"{ws_url}/tags", data={"name": name, "project_id": pid})
    client.post(f"{ws_url}/tags", data={"name": "Shared one"})
    page = client.get(p_url).text
    assert '<form method="post" action="' + p_url + '/tags" id="tag-edits"' in page and "Save tags" in page
    assert "tag-edit.js" in page and "/edit?next=" not in page
    # each row keeps its own Delete form, with the confirm text agent A's dialog reads
    assert page.count('data-confirm="Delete the tag ') == 4
    rows = _tag_rows(page)
    names = {n: (i, c) for i, n, c in rows}
    # swap two names and recolour a third, all in one post
    edited = [(i, {"Alpha": "Beta", "Beta": "Alpha"}.get(n, n), "#aa3300" if n == "Gamma" else c) for i, n, c in rows]
    r = _save(client, p_url, edited)
    assert r.status_code == 303 and r.headers["location"].startswith(f"{p_url}?msg=Saved%203%20tags.")
    with SessionLocal() as db:
        got = {str(t.id): (t.name, t.color) for t in db.scalars(select(Tag).where(Tag.id.in_([uuid.UUID(i) for i, _, _ in rows])))}
    assert got[names["Alpha"][0]][0] == "Beta" and got[names["Beta"][0]][0] == "Alpha"
    assert got[names["Gamma"][0]] == ("Gamma", "#aa3300")
    assert got[names["Shared one"][0]] == ("Shared one", None)  # the default colour shown is not pinned
    # nothing changed
    r = _save(client, p_url, _tag_rows(client.get(p_url).text))
    assert "No%20changes%20to%20save" in r.headers["location"]


def test_edit_tags_reports_each_row_and_keeps_what_was_typed(client):
    ws_url, p_url = _ws_project(client, "Tag errors team")
    pid = p_url.rsplit("/", 1)[1]
    for name in ("One", "Two", "Three"):
        client.post(f"{ws_url}/tags", data={"name": name, "project_id": pid})
    rows = _tag_rows(client.get(p_url).text)
    by = {n: i for i, n, _ in rows}
    typed = [(i, {"One": "One renamed", "Two": "", "Three": "one"}.get(n, n), c) for i, n, c in rows]
    r = _save(client, p_url, typed)
    assert r.status_code == 422
    page = r.text
    assert "Tags not saved: 1 row needs fixing." in page
    assert '<details class="tag-edit" id="tags" open>' in page
    # nothing was saved, and the form shows what was typed
    with SessionLocal() as db:
        assert sorted(db.scalars(select(Tag.name).where(Tag.project_id == uuid.UUID(pid)))) == ["One", "Three", "Two"]
    assert [n for _, n, _ in _tag_rows(page)] == [n for _, n, _ in typed]
    assert re.search(rf'id="tag-err-{by["Two"]}">Give the tag a name.</p>', page)
    # "one" clashes with "One", which this save renames to "One renamed": that's fine
    assert f'tag-err-{by["Three"]}' not in page
    assert f'tag-err-{by["One"]}' not in page
    # an unchanged row is never the one blamed; the renamed row is
    typed = [(i, {"Three": "two"}.get(n, n), c) for i, n, c in rows]
    page = _save(client, p_url, typed).text
    assert re.search(rf'id="tag-err-{by["Three"]}">There is already a tag called “Two” in this project.</p>', page)
    assert f'tag-err-{by["Two"]}' not in page
    first_error = re.search(r'<input name="name" value="two"[^>]*>', page).group(0)
    assert 'aria-invalid="true"' in first_error and "autofocus" in first_error
    # a tag from another project can't be edited from here
    _, other = _ws_project(client, "Other tags team")
    assert _save(client, other, rows[:1]).status_code == 404


def test_import_mapping_offers_the_files_columns(client):
    _, p_url = _ws_project(client, "Columns team")
    page = client.post(f"{p_url}/import", files={"file": ("h.csv", b"Zitat,Etiketten\nx,y\n")}).text
    assert "choose the one that holds the quotes" in page
    sel = re.search(r'<select name="map_text">(.*?)</select>', page, re.S).group(1)
    assert re.findall(r'<option value="([^"]*)"', sel) == ["", "Zitat", "Etiketten"] and ">None</option>" in sel
    assert 'placeholder="column name"' not in page
    # a column picked for a field the file then can't use comes back selected
    again = client.post(f"{p_url}/import", files={"file": ("h.csv", b"Zitat,Etiketten\nx,y\n")},
                        data={"map_tags": "Etiketten", "dry_run": "1"}).text
    assert '<option value="Etiketten" selected>' in again
    fixed = client.post(f"{p_url}/import", files={"file": ("h.csv", b"Zitat\nx\n")}, data={"map_text": "Zitat"})
    assert fixed.status_code == 200 and "Import done" in fixed.text


def test_upload_results_back_button_is_short(client):
    _, p_url = _ws_project(client, "Upload team", project="A project with a very long name " * 4)
    page = client.post(f"{p_url}/transcripts/upload", files=[("files", ("empty.txt", b"", "text/plain"))]).text
    a = re.search(r'<a class="button" href="[^"]+" aria-label="Back to the project ([^"]+)" title="[^"]+">Back to the project</a>', page)
    assert a and a.group(1).startswith("A project with a very long name")


def test_logs_label_every_cell_for_phones(client):
    ws_url, _ = _ws_project(client, "Log team")
    for path, labels in (("audit", ["When (UTC)", "What", "Who", "Details", "IP"]),
                         ("access", ["When (UTC)", "Transcript", "Who", "How", "IP"])):
        page = client.get(f"{ws_url}/{path}").text
        if "<tbody>" not in page:
            continue
        assert '<table class="list log-stack">' in page
        row = re.search(r"<tbody>\s*<tr>(.*?)</tr>", page, re.S).group(1)
        assert re.findall(r'<td data-label="([^"]+)"', row) == labels
    css = client.get("/static/theme.css").text
    assert "table.log-stack td::before { content: attr(data-label);" in css
    assert "body:has(form.search-form) header.top form.search { display: none; }" in css


def test_guide_is_in_the_page_under_the_heading(client):
    _, p_url = _ws_project(client, "Guide team")
    page = client.get(p_url).text
    head = page.index('<div class="page-head">')
    guide = page.index('<aside class="empty guide" id="guide-3"')
    assert head < guide < page.index("<h2>Transcripts")
    assert 'data-guide-slot' in page[head:guide] and "floating" not in page

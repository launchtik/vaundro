"""Design calls A: the Vaundro confirm box instead of the browser's confirm(), tag suggestions, the date
calendar, tag colour swatches and Delete on highlight cards. The look and the keys were checked in Chromium
(ui.js); these pin what the server sends and what it does with the posted fields."""
import pathlib
import re

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Tag
from app.web import TAG_COLORS

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _ws_project(client, ws_name):
    ws_url = client.post("/workspaces", data={"name": ws_name}, follow_redirects=False).headers["location"]
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    return ws_url, p_url


def _transcript_with_highlight(client, p_url, note=""):
    body = "Ana: the export is too slow.\nMe: thanks."
    t_url = client.post(f"{p_url}/transcripts/paste", data={"title": "Call", "body": body},
                        follow_redirects=False).headers["location"].split("?")[0]
    s = body.index("the export")
    h = client.post(f"{t_url}/highlights", json={"start": s, "end": s + 10, "new_tags": ["Export"], "note": note}).json()
    return t_url, h


def test_no_browser_confirm_left_in_templates_or_scripts():
    owned = {"correct.html", "correct.js"}  # owned by the transcription work
    for path in list((ROOT / "app/templates").glob("*.html")) + list((ROOT / "app/static").glob("*.js")):
        if path.name in owned or path.name == "ui.js":
            continue
        text = path.read_text()
        assert not re.search(r"\bconfirm\(", text), path.name
        assert "onsubmit" not in text, path.name


def test_ui_js_is_loaded_once_after_select_js(client):
    page = client.get("/account").text
    assert page.count("ui.js") == 1 and page.index("select.js") < page.index("ui.js")
    js = client.get("/static/ui.js")
    assert js.status_code == 200 and "showModal" in js.text


def test_transcript_page_confirms_and_moves_delete_highlight(client):
    _, p_url = _ws_project(client, "Confirm team")
    t_url, h = _transcript_with_highlight(client, p_url, note="slow every Monday")
    page = client.get(t_url).text
    card = re.search(rf'<article class="hl-card" id="h-{h["id"]}".*?</article>', page, re.S).group(0)
    # Delete is on the card's own line, outside the note box, and asks first
    note = re.search(r'<details class="hl-note">.*?</details>', card, re.S).group(0)
    assert "/delete" not in note
    form = re.search(r'<form method="post" action="[^"]*/h/[^"]+/delete"[^>]*>', card).group(0)
    assert 'data-confirm="Delete this highlight?"' in form and 'data-confirm-action="Delete highlight"' in form
    assert "Its note goes with it." in form
    assert '<button class="link quiet-danger" aria-label="Delete highlight">Delete</button>' in card
    # Deleting the transcript names how many highlights go with it
    assert 'data-confirm="Delete this transcript?" data-confirm-text="Its 1 highlight goes with it. It stays in the recycle bin for 30 days."' in page
    # Tag suggestions: the datalist stays for pages without the script; the popover's field takes several names
    assert '<datalist id="taglist"><option value="Export"></datalist>' in page
    assert 'list="taglist"' in card
    assert 'class="new-tags" data-suggest="taglist" data-multi' in page
    # the date field is still a plain date field; ui.js turns it into the calendar
    assert 'type="date" name="interview_date"' in page


def test_deleting_a_highlight_still_works_without_the_script(client):
    _, p_url = _ws_project(client, "No script team")
    t_url, h = _transcript_with_highlight(client, p_url)
    r = client.post(f"{p_url}/h/{h['id']}/delete", follow_redirects=False)
    assert r.status_code == 303
    assert f'id="h-{h["id"]}"' not in client.get(t_url).text


def test_tag_colour_swatches(client):
    ws_url, p_url = _ws_project(client, "Swatch team")
    pid = p_url.rsplit("/", 1)[1]
    client.post(f"{ws_url}/tags", data={"name": "Plain", "project_id": pid})
    client.post(f"{ws_url}/tags", data={"name": "Own", "project_id": pid, "color": "#c2410c"})
    with SessionLocal() as db:
        plain = db.scalar(select(Tag).where(Tag.name == "Plain", Tag.project_id == pid)).id
        own = db.scalar(select(Tag).where(Tag.name == "Own", Tag.project_id == pid)).id
    page = client.get(p_url).text
    assert 'type="color"' not in page
    rows = {m.group(1): m.group(0) for m in re.finditer(r'<li class="tag-row">.*?value="([^"]+)" data-was="[^"]*" aria-label="Rename.*?</li>', page, re.S)}
    assert set(rows) == {"Plain", "Own"}
    for name, row in rows.items():
        group = re.search(r'<div class="swatches" role="radiogroup" aria-label="Colour of ' + name + '">.*?</div>', row, re.S).group(0)
        assert group.count('type="radio" name="color-') == len(TAG_COLORS) + 1 + (name == "Own")
        assert all(f'value="{hex}"' in group for hex, _ in TAG_COLORS)
    assert 'value="default" form="tag-edits" data-was="default" checked' in rows["Plain"] and rows["Plain"].count(" checked") == 1
    # a colour that isn't one of the swatches stays offered, and chosen
    assert 'value="#c2410c" form="tag-edits" data-was="#c2410c" checked' in rows["Own"] and rows["Own"].count(" checked") == 1

    def color(tid):
        with SessionLocal() as db:
            return db.get(Tag, tid).color

    # Saving with Default still chosen keeps the tag on the theme's colour; a swatch sets its colour
    client.post(f"{ws_url}/tags/{plain}/edit", data={"name": "Plain", "color": "default"})
    assert color(plain) is None
    client.post(f"{ws_url}/tags/{plain}/edit", data={"name": "Plain", "color": TAG_COLORS[3][0]})
    assert color(plain) == TAG_COLORS[3][0]
    # Default takes the colour off again; no colour sent leaves it alone; anything else is ignored
    client.post(f"{ws_url}/tags/{own}/edit", data={"name": "Own"})
    assert color(own) == "#c2410c"
    client.post(f"{ws_url}/tags/{own}/edit", data={"name": "Own", "color": "red; x"})
    assert color(own) == "#c2410c"
    client.post(f"{ws_url}/tags/{own}/edit", data={"name": "Own", "color": "default"})
    assert color(own) is None


def test_swatch_colours_read_in_light_and_dark():
    """A chip writes in color-mix(in srgb, colour 80%, text colour) on the card: at least 4.5:1 in both themes."""
    def rgb(h):
        return [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]

    def lum(c):
        c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def ratio(a, b):
        hi, lo = sorted((lum(a), lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    themes = [("#16161a", "#ffffff"), ("#ececef", "#1b1b1f")]  # theme.css --fg / --card, light and dark
    for hex, _ in TAG_COLORS:
        for fg, card in themes:
            ink = [0.8 * t + 0.2 * f for t, f in zip(rgb(hex), rgb(fg))]
            assert ratio(ink, rgb(card)) >= 4.5, (hex, fg)


def test_other_deletes_use_the_confirm_box(client):
    ws_url, _ = _ws_project(client, "Delete team")
    slug = ws_url.rsplit("/", 1)[1]
    settings = client.get(f"{ws_url}/settings").text
    form = re.search(r'<form method="post" action="/w/[^"]+/delete".*?</form>', settings, re.S).group(0)
    assert 'data-confirm="Delete Delete team and everything in it?"' in form and 'data-confirm-action="Delete workspace"' in form
    assert f'<code>{slug}</code>' in form and 'name="confirm" required' in form  # the typed confirmation stays
    client.post("/account/tokens", data={"name": "nightly", "scope": "read"})
    account = client.get("/account").text
    assert 'data-confirm="Revoke the token “nightly”?"' in account and 'data-confirm-action="Revoke token"' in account
    members = client.get(f"{ws_url}/members").text
    assert "confirm(" not in members

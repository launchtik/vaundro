"""Keyboard shortcuts (master plan step 46, all plans): the sheet that ? opens, the Help page's list, the
Previous/Next interview links the n and p keys follow, and checks that shortcuts.js does what app/shortcuts.py says
and keeps out of fields and the browser's and screen readers' keys. The keys themselves run in tests/browser."""
import re
from pathlib import Path

from markupsafe import escape

from app import shortcuts
from tests.helpers import make_project
from tests.test_auth import add_member

JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "shortcuts.js").read_text()


def _sheet(html: str) -> str:
    m = re.search(r'<dialog class="kb-sheet"[^>]*>(.*?)</dialog>', html, re.S)
    assert m, "no shortcuts sheet"
    return m[1]


def _keys_in(html: str) -> list[str]:
    return [" ".join(re.findall(r"<kbd>(.*?)</kbd>", dt)) for dt in re.findall(r"<dt>(.*?)</dt>", html, re.S)]


def test_every_listed_key_is_handled_by_the_script():
    handled = set(re.findall(r'case "(.)":', JS))
    for s in shortcuts.all_shortcuts():
        if s.keys[0] == "g":
            assert len(s.keys) == 2 and "g" in handled
            assert re.search(rf'(?:\b{s.keys[1]}:|k === "{s.keys[1]}")', JS), s
        elif s.keys == ("?",):
            assert 'k === "?"' in JS
        else:
            assert s.keys[0] in handled, s
    # nothing the script handles is missing from the sheet
    listed = {s.keys[0] for s in shortcuts.all_shortcuts()}
    assert handled <= listed


def test_script_keeps_out_of_fields_and_modifier_keys():
    assert "e.ctrlKey || e.metaKey || e.altKey" in JS and "e.isComposing" in JS and "e.defaultPrevented" in JS
    for sel in ("input", "textarea", "select", "contenteditable", "[role=combobox]", "[role=listbox]", "dialog[open]"):
        assert sel in JS, sel
    for s in shortcuts.all_shortcuts():                     # single keys or g-then-a-key, no chords
        assert all(len(k) == 1 for k in s.keys) and len(s.keys) <= 2
    assert "vaundro-shortcuts-off" in JS                    # can be turned off (WCAG 2.1.4)


def test_sheet_for_signed_in_people_only_and_editor_keys_for_editors(client, new_client):
    ws, proj = make_project(client)
    page = client.get(f"/p/{proj['id']}").text
    sheet = _sheet(page)
    keys = _keys_in(sheet)
    assert {"/", "?", "g i", "g w", "g h", "g p", "j", "k", "o", "h", "t", "n", "p"} == set(keys)
    assert "data-kb-switch" in sheet and "shortcuts.js" in page
    assert re.search(r'<a href="/help#shortcuts" data-kb-open[^>]*>(<svg.*?</svg>)?Keyboard shortcuts', page)

    viewer = new_client()
    add_member(client, ws, viewer.email, "viewer")
    keys = _keys_in(_sheet(viewer.get(f"/p/{proj['id']}").text))
    assert "h" not in keys and "t" not in keys and "j" in keys

    out = client.__class__(client.app)                       # signed out: the Help page, no sheet or script
    help_page = out.get("/help").text
    assert "kb-sheet" not in help_page and "shortcuts.js" not in help_page
    assert 'id="shortcuts"' in help_page and "<kbd>?</kbd>" in help_page


def test_help_page_lists_every_shortcut(client):
    html = client.get("/help").text
    section = html.split('id="shortcuts"', 1)[1].split('id="still-stuck"', 1)[0]
    assert len(_keys_in(section)) == len(shortcuts.all_shortcuts())
    for s in shortcuts.all_shortcuts():
        assert str(escape(s.action)) in section


def test_previous_and_next_interview_follow_the_project_list(client):
    _, proj = make_project(client)
    url = f"/api/v1/projects/{proj['id']}/transcripts"
    old = client.post(url, json={"title": "Old call", "body": "one two three", "allow_duplicate": True, "interview_date": "2026-10-01"}).json()
    mid = client.post(url, json={"title": "Mid call", "body": "one two three", "allow_duplicate": True, "interview_date": "2026-11-01"}).json()
    new = client.post(url, json={"title": "New call", "body": "one two three", "allow_duplicate": True, "interview_date": "2026-12-01"}).json()
    table = client.get(f"/p/{proj['id']}").text.split('<table class="list stack-sm rows-link rows-cards">', 1)[1].split("</table>")[0]
    listed = re.findall(r'<a href="/p/[^/]+/t/([^"]+)">', table)
    assert listed == [new["id"], mid["id"], old["id"]]

    def near(t):
        html = client.get(f"/p/{proj['id']}/t/{t['id']}").text
        prev = re.search(r'href="/p/[^/]+/t/([^"]+)" rel="prev" data-kb-prev', html)
        nxt = re.search(r'href="/p/[^/]+/t/([^"]+)" rel="next" data-kb-next', html)
        return prev and prev[1], nxt and nxt[1]

    assert near(new) == (None, mid["id"])
    assert near(mid) == (new["id"], old["id"])
    assert near(old) == (mid["id"], None)


def test_one_interview_has_no_previous_or_next(client):
    _, proj = make_project(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "Only", "body": "hello there"}).json()
    assert "t-near" not in client.get(f"/p/{proj['id']}/t/{t['id']}").text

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


def test_notices_open_the_box_they_are_in(client):
    """A notice for a button inside a <details> (AI settings, AI summary, Transcript details) opens that box
    after the reload, and an address that points at a box (#summary after Summarise with AI, #ai) opens it."""
    js = client.get("/static/place.js").text
    assert 'el.closest("details:not([open])")' in js
    assert "if (flash && anchor) reveal(anchor);" in js
    assert 'revealHash(location.hash || root.getAttribute("data-place-hash"))' in js
    assert "anchor.checkVisibility" in js
    assert 'current.scrollIntoView({ block: "nearest" })' in js
    # on phones the transcript page then shows the highlights side, where those boxes are
    focus = client.get("/static/highlight-focus.js").text
    assert 'inList(document.querySelector(".notice-pop"))' in focus
    _, _, t_url = _transcript(client, body="Ana: The export is slow.", name="Notice Team")
    page = client.get(t_url).text
    assert '<details id="summary"' in page and '<details class="settings" id="details">' in page


def test_account_delete_asks_before_it_goes(new_client):
    """The typed confirmation stays; ui.js asks once more in its confirm box (data-confirm)."""
    page = new_client().get("/account").text
    form = re.search(r'<form method="post" action="/account/delete".*?</form>', page, re.S).group(0)
    assert 'name="confirm"' in form
    assert 'data-confirm="Delete your account?"' in form and "onsubmit" not in form


def test_guide_sheet_never_hides_forms(client):
    """The "Sheet N of 4" guide is part of the page, under the heading: nothing floats over the content, so it
    never covers a form or a row. Closed, it is a small button beside the heading, not a tab in a corner."""
    css = client.get("/static/theme.css").text
    assert ".empty.floating" not in css and ".guide-tab" not in css and "--sheet-room" not in css
    guide = css[css.index(".empty.guide {"):]
    assert "position: fixed" not in guide.split("\n", 1)[0]
    js = client.get("/static/sheet.js").text
    assert "data-guide-slot" in js and "position" not in js


def _contrast(a, b):
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_dark_mode_error_and_chip_text_reads(client):
    """Dark is the default and light mode (the sidebar switch, and paper) sets its own --danger and --warn: each
    mode's must read at 4.5:1 on its own grounds (the light ones were 2.6:1 on the dark card). A chosen chip writes
    in white or black by its colour instead of always white (2.47:1 on the dark accent)."""
    css = client.get("/static/theme.css").text
    darks = re.findall(r"--bg: #111113;.*?color-scheme: dark;", css, re.S)
    lights = re.findall(r"--bg: #f3f3f0;.*?color-scheme: light;", css, re.S)
    assert len(darks) == 1 and len(lights) == 2  # :root[data-mode=light] and @media print
    for block in darks + lights:
        danger = re.search(r"--danger: (#[0-9a-f]{6})", block).group(1)
        warn = re.search(r"--warn: (#[0-9a-f]{6})", block).group(1)
        for bg in re.findall(r"--(?:bg|card|soft|accent-soft|rail): (#[0-9a-f]{6})", block):
            assert _contrast(danger, bg) >= 4.5 and _contrast(warn, bg) >= 4.5, (bg, danger, warn)
    assert "color: oklch(from var(--t) clamp(0, (0.56 - l) * 1000, 1) 0 0)" in css


def test_long_unbroken_text_wraps(client):
    """Names, descriptions, transcript text and tags typed without spaces wrap inside their box instead of
    widening the page; the highlight popover's tag list scrolls; breadcrumbs end in "…" instead of being cut."""
    css = client.get("/static/style.css").text
    rule = re.search(r"/\* long words and links.*?\{ overflow-wrap: anywhere; \}", css, re.S).group(0)
    for sel in ("h1", ".lead", ".lead-more", ".body", "main p", "main li", "main label", "table.list td"):
        assert sel in rule, sel
    assert re.search(r"\.chip \{[^}]*max-width: 100%; overflow-wrap: anywhere;", css)
    assert ".popover .pick { max-height: min(12rem, 32vh); overflow-y: auto;" in css
    assert ".crumbs > a:first-child { flex-shrink: 1e6; max-width: 16rem; }" in css
    assert ".crumbs > :last-child { flex-shrink: 1; max-width: 32rem; }" in css
    long = "Supercalifragilisticexpialidocious" * 4
    _, p_url, t_url = _transcript(client, body=f"Ana: see https://example.com/{'a/b' * 80} and {long}.", name="W" + long[:100])
    page = client.get(p_url).text
    assert '<table class="list stack-sm rows-link rows-cards">' in page


def test_tagging_on_a_filtered_highlights_page_keeps_the_filter(client):
    """The tag and untag forms on a card come back to the page with its filter, encoded so "&" survives."""
    body = "Ana: The export is slow every Monday."
    _, p_url, t_url = _transcript(client, body=body, name="Filter Team")
    hid = client.post(f"{t_url}/highlights", json={"start": body.index("The"), "end": len(body)}).json()["id"]
    want = f"{p_url}/highlights%3Funtagged%3D1%26x%3Da%2526b"
    page = client.get(f"{p_url}/highlights?untagged=1&x=a%26b").text
    assert f'/h/{hid}/tag?next={want}"' in page
    r = client.post(f"{p_url}/h/{hid}/tag?next={want}", data={"name": "Speed"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{p_url}/highlights?untagged=1&x=a%26b"
    page = client.get(f"{p_url}/highlights?tag=nope").text
    assert re.search(rf'/h/{hid}/untag/[0-9a-f-]+\?next={p_url}/highlights%3Ftag%3Dnope"', page)


def test_typed_highlight_moves_between_repeated_matches(client):
    """Highlight by typing: when the words are said more than once, the popover shows which match it is
    on, with Previous and Next, and Find again moves on. The popover slides under the sticky header."""
    _, _, t_url = _transcript(client, body="Ana: okay. Sam: okay, okay.", name="Matches Team")
    page = client.get(t_url).text
    assert 'class="match-nav" hidden' in page and 'class="prev secondary"' in page and 'class="next secondary"' in page
    js = client.get("/static/transcript.js").text
    assert "this is the first" not in js
    assert "found.i + 1" in js and "found.i - 1" in js
    assert 'pop.style.visibility = "hidden"' in js   # out of sight while its words are scrolled away
    css = client.get("/static/theme.css").text
    assert ".top { z-index: 12; }" in css

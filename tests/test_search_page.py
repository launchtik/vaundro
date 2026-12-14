"""The web search page: results grouped by interview, with where each match was found."""
import re

from tests.helpers import make_project


def _hl(client, pid, tid, body, phrase, tag_ids=(), note=None):
    s = body.index(phrase)
    h = client.post(f"/api/v1/projects/{pid}/highlights", json={
        "transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase), "tag_ids": list(tag_ids)}).json()
    if note:
        client.patch(f"/api/v1/projects/{pid}/highlights/{h['id']}", json={"note": note})
    return h


def _setup(client):
    ws, proj = make_project(client, "Search page study")
    pid, wid = proj["id"], ws["id"]
    a = ("Interviewer: Did you pause your plan?\nGrace: I would want to pause it myself next time.\n"
         "Interviewer: Anything else?\nGrace: The recipes got boring.")
    b = "Interviewer: Why did you leave?\nTom: I paused for three months first.\nTom: Then I cancelled."
    ta = client.post(f"/api/v1/projects/{pid}/transcripts", json={
        "title": "Grace, cooking for one", "participant": "Grace Mbeki", "interview_date": "2026-11-10", "body": a}).json()
    tb = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Tom call", "body": b}).json()
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Pausing"}).json()
    h = _hl(client, pid, ta["id"], a, "I would want to pause it myself next time.", [tag["id"]], note="Wants to pause on the web")
    h2 = _hl(client, pid, ta["id"], a, "The recipes got boring.", note="Would pause if it were easier")
    return ws, proj, ta, tb, tag, h, h2


def test_results_grouped_by_interview_with_counts_and_sources(client):
    ws, proj, ta, tb, tag, h, h2 = _setup(client)
    html = client.get(f"/p/{proj['id']}/search", params={"q": "pause"}).text
    # Grace: transcript line 1, highlight (quote + note), highlight matched only in its note. Tom: one line.
    assert "4 matches</strong> across 2 interviews" in html
    groups = re.findall(r'<li class="group">.*?</ol>\s*</li>', html, re.S)
    assert len(groups) == 2
    grace = next(g for g in groups if "Grace Mbeki" in g)
    assert "November 10, 2026" in grace and "3 matches" in grace
    assert grace.count('class="badge">Transcript') == 1          # line 2 is covered by the highlight: shown once
    assert grace.count('class="badge">Highlight') == 1
    assert grace.count('class="badge">Research note') == 1
    assert "Research note</span> Wants to <mark>pause</mark>" in grace
    assert ">Pausing<" in grace                                   # the highlight's tag
    assert f'/t/{ta["id"]}#h-{h["id"]}' in grace
    at = re.search(rf'/t/{ta["id"]}\?at=(\d+)-(\d+)#found', grace)
    assert at
    body = client.get(f"/api/v1/projects/{proj['id']}/transcripts/{ta['id']}").json()["body"]
    assert body[int(at[1]):int(at[2])] == "Interviewer: Did you pause your plan?"
    # Reading order inside a group: the earlier line comes before the highlight.
    assert grace.index('badge">Transcript') < grace.index('badge">Highlight') < grace.index('badge">Research note')
    tom = next(g for g in groups if "Tom call" in g)
    assert "<mark>paused</mark>" in tom and "1 match<" in tom


def test_found_passage_is_marked_on_the_transcript_page(client):
    ws, proj, ta, tb, *_ = _setup(client)
    body = client.get(f"/api/v1/projects/{proj['id']}/transcripts/{tb['id']}").json()["body"]
    s = body.index("Tom: I paused")
    e = body.index("\n", s)
    html = client.get(f"/p/{proj['id']}/t/{tb['id']}", params={"at": f"{s}-{e}"}).text
    assert html.count('id="found"') == 1
    parts = re.findall(r'<span class="[^"]*\bfound\b[^"]*"[^>]*>([^<]*)</span>', html)
    assert "".join(parts) == "Tom: I paused for three months first."
    # Bad or out-of-range values are ignored, not an error.
    for bad in ("x", "10-5", "999999-9999999", "1-2-3"):
        r = client.get(f"/p/{proj['id']}/t/{tb['id']}", params={"at": bad})
        assert r.status_code == 200 and 'id="found"' not in r.text


def test_tag_filter_common_words_and_workspace_scope(client):
    ws, proj, ta, tb, tag, h, h2 = _setup(client)
    tagged = client.get(f"/p/{proj['id']}/search", params={"q": "pause", "tag": tag["id"]}).text
    assert "1 match</strong> across 1 interview" in tagged and 'badge">Transcript' not in tagged
    assert "skips" in client.get(f"/p/{proj['id']}/search", params={"q": "not the"}).text
    assert client.get(f"/p/{proj['id']}/search", params={"q": "pause", "tag": "not-a-uuid"}).status_code == 200
    wide = client.get(f"/w/{ws['slug']}/search", params={"q": "cancelled"}).text
    assert "Search page study" in wide and "Tom call" in wide
    assert "Nothing matched" in client.get(f"/p/{proj['id']}/search", params={"q": "zebra"}).text


def test_title_only_match_and_escaping(client):
    ws, proj = make_project(client, "Escaping study")
    client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={
        "title": "Onboarding <b>call</b>", "body": "We talked about <script>alert(1)</script> setup."})
    html = client.get(f"/p/{proj['id']}/search", params={"q": "onboarding"}).text
    assert 'badge">Name' in html and "<b>call</b>" not in html
    html = client.get(f"/p/{proj['id']}/search", params={"q": "setup"}).text
    assert "<script>alert" not in html and "<mark>setup</mark>" in html


def test_unlinked_quotes_get_their_own_group(client):
    ws, proj = make_project(client, "Unlinked study")
    csv = "Highlight,Tags\nThe invoice screen is confusing,Billing\n"
    r = client.post(f"/api/v1/projects/{proj['id']}/imports/dovetail-csv",
                    files={"file": ("highlights.csv", csv.encode(), "text/csv")})
    assert r.status_code == 200, r.text
    html = client.get(f"/p/{proj['id']}/search", params={"q": "invoice"}).text
    assert "Imported quotes with no transcript" in html and "1 in quotes with no transcript" in html
    assert f"/p/{proj['id']}/highlights#h-" in html and "Open in highlights" in html

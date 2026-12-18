"""Citation navigation: a quote an AI answer or summary cited opens its transcript at that quote, lit up, with the
way back; repeated quotes keep pointing at the one that was cited; edits made after the answer are noticed."""
import html
import re
import uuid

import pytest
from sqlalchemy import update

from app import citations
from app.ai import providers
from app.db import SessionLocal
from app.models import Transcript
from tests.helpers import make_project

BODY = ("Ana: How was setup?\n"
        "Ben: Too expensive for us.\n"
        "Ana: And the invoices?\n"
        "Ben: Invoices are quick. Honestly? Too expensive for us.")
QUOTE = "Too expensive for us."


# --- where a quote sits (app/citations.py) --------------------------------------

def test_locate_exact_moved_changed_unverified():
    first, second = BODY.find(QUOTE), BODY.rfind(QUOTE)
    assert first != second
    # the saved offsets still hold: that occurrence, not the first one in the text
    assert citations.locate(BODY, QUOTE, second, second + len(QUOTE)) == citations.Place("exact", second, second + len(QUOTE))
    # text added before both: the occurrence nearest the saved offsets, so still the second one
    edited = "Ana: (call starts late)\n" + BODY
    p = citations.locate(edited, QUOTE, second, second + len(QUOTE))
    assert p.status == "moved" and p.start == edited.rfind(QUOTE)
    p = citations.locate(edited, QUOTE, first, first + len(QUOTE))
    assert p.status == "moved" and p.start == edited.find(QUOTE)
    # the cited words corrected away (the correction marks the citation edited): where they were, on whole words,
    # never the same sentence said elsewhere
    gone = BODY[:second] + "Too pricey for a team our size." + BODY[second + len(QUOTE):]
    p = citations.locate(gone, QUOTE, second, second + len(QUOTE), edited=True)
    assert p.status == "changed" and p.found and gone[p.start:p.end].startswith("Too pricey")
    # without that mark (text changed outside Vaundro's corrections) the nearest copy is a best guess, and says so
    p = citations.locate(gone, QUOTE, second + 3, second + 3 + len(QUOTE))
    assert p.status == "moved" and p.start == first and p.copies == 1
    p = citations.locate("Ana: hi\n" + BODY, QUOTE, second + 3, second + 3 + len(QUOTE))
    assert p.status == "moved" and p.copies == 2
    # put back as it was: found at its place again
    assert citations.locate(BODY, QUOTE, second, second + len(QUOTE), edited=True).status == "exact"
    assert citations.locate(BODY[:10], QUOTE, second, second + len(QUOTE)) == citations.Place("changed")
    assert citations.locate(BODY, QUOTE, None, None).status == "unverified"
    # tolerant like the analysis: case, curly quotes and spacing
    assert citations.locate(BODY, "too   expensive for us", second, second + len(QUOTE)).status == "exact"


def test_parse_ref():
    rid = uuid.uuid4()
    assert citations.parse_ref(f"{rid}.2") == (rid, 2)
    for bad in ("", "2", f"{rid}", f"{rid}.x", f"{rid}.1234", "not-a-uuid-not-a-uuid-not-a-uuid-123.1"):
        assert citations.parse_ref(bad) is None


# --- the pages ---------------------------------------------------------------------

class Quoting:
    """Cites the quote twice: from the passage that says it second, then from the one that says it first."""
    name, model = "fake", "quoting"

    def generate_json(self, *, system, prompt, schema, max_tokens=16000):
        items = providers.FakeProvider._items(prompt, "P")
        later = next(pid for pid, _, text in items if "Honestly" in text)
        earlier = next(pid for pid, _, text in items if QUOTE in text and "Honestly" not in text)
        if prompt.startswith("TASK: summary"):
            return {"summary": "Price is the problem.",
                    "key_points": [{"point": "Too expensive", "passage_id": later, "quote": QUOTE}]}
        return {"answer": "Ben finds it too expensive [1], and said so early too [2].",
                "citations": [{"passage_id": later, "quote": QUOTE}, {"passage_id": earlier, "quote": QUOTE}]}


@pytest.fixture
def study(client):
    providers.set_provider_override(lambda db, ws: Quoting())
    try:
        ws, proj = make_project(client, "Citations")
        pid = proj["id"]
        t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Ben call", "body": BODY}).json()
        client.post(f"/p/{pid}/ai/ask", data={"question": "What about price?"})
        ans = client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "answer"}).json()[0]
        yield ws, pid, t, ans
    finally:
        providers.set_provider_override(None)


def found_at(page: str) -> int:
    """Character offset in the transcript text where the marked passage starts."""
    inner = page.split('class="body', 1)[1].split(">", 1)[1]
    before = inner.split('id="found"', 1)[0].rsplit("<span", 1)[0]
    return len(html.unescape(re.sub(r"<[^>]+>", "", before)))


def body_of(client, pid, tid):
    return client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()["body"]


def set_body(tid, body):
    with SessionLocal() as db:
        db.execute(update(Transcript).where(Transcript.id == uuid.UUID(tid)).values(body=body))
        db.commit()


def test_answer_links_open_the_transcript_at_each_quote(client, study):
    _, pid, t, ans = study
    rid, body = ans["id"], body_of(client, pid, t["id"])
    c1, c2 = ans["result"]["citations"]
    assert (c1["start_offset"], c2["start_offset"]) == (body.rfind(QUOTE), body.find(QUOTE))

    page = client.get(f"/p/{pid}/ai").text
    for n in (1, 2):
        assert f'id="ref-{rid}-{n}" href="/p/{pid}/t/{t["id"]}?cite={rid}.{n}#found"' in page
        assert f'aria-label="Quote {n}, in Ben call"' in page
        assert f'id="c-{rid}-{n}"' in page
    # the transcript title under each quote opens it at the quote too
    assert f'href="/p/{pid}/t/{t["id"]}?cite={rid}.1#found" title="Show this quote in the transcript"' in page

    # the same words twice: each link lands on its own occurrence
    for n, c in ((1, c1), (2, c2)):
        r = client.get(f"/p/{pid}/t/{t['id']}?cite={rid}.{n}")
        assert found_at(r.text) == c["start_offset"]
        assert 'class="found cited" id="found" tabindex="-1" aria-describedby="cite-from cite-status"' in r.text
        assert f'Quote {n} in the AI answer to “What about price?”' in r.text
        assert f'class="cite-back" href="/p/{pid}/ai?r={rid}#ref-{rid}-{n}">Back to the answer' in r.text
        assert 'class="link cite-again">Show the quote again' in r.text
        assert "edited" not in r.text.split('id="cite-status"')[1].split("</p>")[0]


def correct_line(client, pid, tid, index, text, speaker):
    r = client.post(f"/p/{pid}/t/{tid}/lines/{index}", data={"text": text, "speaker": speaker}, follow_redirects=False)
    assert r.status_code == 303, r.text


def test_corrections_carry_citations_along(client, study):
    _, pid, t, ans = study
    rid = ans["id"]
    # a correction above both quotes: each citation still points at its own words
    correct_line(client, pid, t["id"], 0, "So, how was the setup for you?", "Ana")
    body = body_of(client, pid, t["id"])
    for n, at in ((1, body.rfind(QUOTE)), (2, body.find(QUOTE))):
        r = client.get(f"/p/{pid}/t/{t['id']}?cite={rid}.{n}").text
        assert found_at(r) == at and 'class="found cited" id="found"' in r
        assert "edited" not in r.split('id="cite-status"')[1].split("</p>")[0]

    # the later quote's words corrected away: its citation shows where they were and says so; it does not jump to
    # the same sentence said earlier in the call. The earlier citation is untouched.
    correct_line(client, pid, t["id"], 3, "Invoices are quick. Honestly? Too pricey for a team our size.", "Ben")
    body = body_of(client, pid, t["id"])
    r = client.get(f"/p/{pid}/t/{t['id']}?cite={rid}.1").text
    assert 'class="found cited stale" id="found"' in r and found_at(r) == body.find("Too pricey")
    assert "the quoted words are no longer in it. The marked passage is where they were." in r
    r = client.get(f"/p/{pid}/t/{t['id']}?cite={rid}.2").text
    assert found_at(r) == body.find(QUOTE) and "stale" not in r.split('id="found"')[0][-80:]
    page = client.get(f"/p/{pid}/ai").text
    item = page.split(f'id="c-{rid}-1"')[1].split("</li>")[0]
    assert "these words are no longer in it" in item and "See where they were" in item
    assert "Save as highlight" not in item
    assert f'id="ref-{rid}-1" href="#c-{rid}-1"' in page  # [1] leads to the warning, not into the transcript
    assert f'id="ref-{rid}-2" href="/p/{pid}/t/{t["id"]}?cite={rid}.2#found"' in page

    # corrected back: found at its place again
    correct_line(client, pid, t["id"], 3, "Invoices are quick. Honestly? Too expensive for us.", "Ben")
    r = client.get(f"/p/{pid}/t/{t['id']}?cite={rid}.1").text
    assert 'class="found cited" id="found"' in r and found_at(r) == body_of(client, pid, t["id"]).rfind(QUOTE)


def test_text_changed_outside_corrections(client, study):
    _, pid, t, ans = study
    rid, body = ans["id"], body_of(client, pid, t["id"])
    moved = "Ana: Sorry, I'm late.\n" + body
    set_body(t["id"], moved)
    r = client.get(f"/p/{pid}/t/{t['id']}?cite={rid}.1").text
    # the same words are in the call twice: the nearest one, and the note says it is a best guess
    assert found_at(r) == moved.rfind(QUOTE)
    assert "These words are in it 2 times; this is the one nearest where the quote was." in r


def test_deleted_transcript(client, study):
    _, pid, t, ans = study
    client.delete(f"/api/v1/projects/{pid}/transcripts/{t['id']}")
    page = client.get(f"/p/{pid}/ai").text
    assert "The interview this quote came from has been deleted." in page
    assert f"?cite={ans['id']}.1" not in page


def test_back_to_an_older_answer(client, study):
    _, pid, _, ans = study
    for i in range(10):
        client.post(f"/p/{pid}/ai/ask", data={"question": f"Price, take {i}?"})
    assert f'id="answer-{ans["id"]}"' not in client.get(f"/p/{pid}/ai").text
    page = client.get(f"/p/{pid}/ai?r={ans['id']}").text
    assert f'id="ref-{ans["id"]}-1"' in page


def test_cite_refs_from_elsewhere_are_ignored(client, study):
    _, pid, t, ans = study
    _, other = make_project(client, "Other")
    t2 = client.post(f"/api/v1/projects/{other['id']}/transcripts", json={"title": "x", "body": BODY}).json()
    # another project's answer on this project's transcript, this answer on another transcript, nonsense
    for url in (f"/p/{other['id']}/t/{t2['id']}?cite={ans['id']}.1", f"/p/{pid}/t/{t['id']}?cite={ans['id']}.9",
                f"/p/{pid}/t/{t['id']}?cite={uuid.uuid4()}.1", f"/p/{pid}/t/{t['id']}?cite=%3Cscript%3E"):
        r = client.get(url)
        assert r.status_code == 200 and "cite-bar" not in r.text.split("</style>")[-1].split('<div id="body"')[0]
        assert 'id="found"' not in r.text


def test_viewer_can_follow_a_citation(client, study, new_client):
    from tests.test_private_projects import join
    ws, pid, t, ans = study
    viewer = new_client()
    join(ws["id"], viewer.email, "viewer")
    r = viewer.get(f"/p/{pid}/t/{t['id']}?cite={ans['id']}.2")
    assert r.status_code == 200 and 'id="found"' in r.text and "Back to the answer" in r.text


def test_summary_key_points_open_at_their_quote(client, study):
    _, pid, t, _ = study
    client.post(f"/p/{pid}/t/{t['id']}/ai/summary")
    s = client.get(f"/api/v1/projects/{pid}/ai/results", params={"kind": "summary"}).json()[0]
    page = client.get(f"/p/{pid}/t/{t['id']}").text
    assert 'id="kp-1"' in page and f'href="/p/{pid}/t/{t["id"]}?cite={s["id"]}.1#found">Show in the transcript' in page
    r = client.get(f"/p/{pid}/t/{t['id']}?cite={s['id']}.1").text
    assert found_at(r) == body_of(client, pid, t["id"]).rfind(QUOTE)
    assert 'class="cite-back" href="#kp-1">Back to the summary' in r and "key point 1 of the AI summary" in r


def test_scripts_for_keyboard_and_replay(client):
    js = client.get("/static/highlight-focus.js").text
    assert ".cite-again" in js and "found.focus" in js and 'details:not([open])' in js
    css = client.get("/static/theme.css").text
    assert "@keyframes cite-light" in css and ".body .found.cited.stale" in css
    assert "prefers-reduced-motion: reduce) {\n  .body .found.cited" in css

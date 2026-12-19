"""AI tag suggestions (app/ai/tag_suggest.py, app/tag_suggest_web.py, master plan step 63): the AI proposes existing
tags for passages of an interview, and a person accepts or rejects each one."""
import uuid

import pytest
from sqlalchemy import select

from app.ai import providers, tag_suggest
from app.ai.providers import AIError, FakeProvider
from app.db import SessionLocal
from app.models import AuditEvent, Highlight, TagSuggestion, TagSuggestionRun, Transcript
from tests.helpers import make_project
from tests.test_private_projects import join

BODY = ("Mina: The price was a shock for our team. We almost left.\n"
        "Interviewer: What about setup?\n"
        "Mina: Setup took an afternoon. Support answered fast.\n")


@pytest.fixture
def fake_ai():
    providers.set_provider_override(lambda db, ws: FakeProvider())
    yield
    providers.set_provider_override(None)


def _tag(client, ws, name):
    r = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": name})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _interview(client, pid, body=BODY, title="Call with Mina"):
    r = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": title, "participant": "Mina", "body": body,
                                                                       "allow_duplicate": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _setup(client, name="Suggest"):
    ws, proj = make_project(client, name)
    tags = {n: _tag(client, ws, n) for n in ("Pricing", "Setup", "Churn risk")}
    return ws, proj, tags, _interview(client, proj["id"])


def _pending(client, pid, tid=None):
    r = client.get(f"/api/v1/projects/{pid}/tag-suggestions", params={"transcript_id": tid} if tid else None)
    assert r.status_code == 200, r.text
    return r.json()


def test_suggest_then_accept_and_reject(client, fake_ai):
    ws, proj, tags, tid = _setup(client)
    pid = proj["id"]
    page = client.get(f"/p/{pid}/t/{tid}").text
    assert 'id="suggestions"' in page and "Suggest tags with AI" in page

    r = client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions", follow_redirects=True)
    assert "3 tag suggestions to review. Nothing is tagged until you accept one." in r.text
    got = _pending(client, pid, tid)
    names = sorted(s["tag_name"] for s in got)
    assert names == ["Pricing", "Setup", "Setup"]  # only tags that exist; "Churn risk" fits nothing
    for s in got:  # every quote is the interview's own words, at its offsets
        assert BODY[s["start_offset"]:s["end_offset"]] == s["quote"]
    assert client.get(f"/api/v1/projects/{pid}/highlights").json() == []  # nothing applied yet
    assert "Suggested tags <small>3</small>" in client.get(f"/p/{pid}").text

    price = next(s for s in got if s["tag_name"] == "Pricing")
    assert price["quote"] == "The price was a shock for our team."
    r = client.post(f"/p/{pid}/tag-suggestions/{price['id']}/accept", follow_redirects=True)
    assert "Tagged Pricing." in r.text
    hls = client.get(f"/api/v1/projects/{pid}/highlights").json()
    assert len(hls) == 1 and hls[0]["text"] == price["quote"]
    with SessionLocal() as db:
        h = db.get(Highlight, uuid.UUID(hls[0]["id"]))
        assert h.source == "suggested" and [t.name for t in h.tags] == ["Pricing"]

    for s in got:
        if s["tag_name"] == "Setup":
            assert client.post(f"/p/{pid}/tag-suggestions/{s['id']}/reject", follow_redirects=False).status_code == 303
    assert _pending(client, pid, tid) == []
    # Asked again: what was accepted or rejected is never suggested again
    r = client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions", follow_redirects=True)
    assert "No new tag suggestions" in r.text and _pending(client, pid) == []
    # deciding twice is refused
    r = client.post(f"/p/{pid}/tag-suggestions/{price['id']}/reject", follow_redirects=True)
    assert "already accepted" in r.text


def test_existing_highlight_gets_the_tag(client, fake_ai):
    ws, proj, tags, tid = _setup(client, "Existing")
    pid = proj["id"]
    s0 = BODY.index("Setup took an afternoon.")
    hid = client.post(f"/api/v1/projects/{pid}/highlights",
                      json={"transcript_id": tid, "start_offset": s0, "end_offset": s0 + len("Setup took an afternoon."),
                            "tag_ids": [tags["Setup"]]}).json()["id"]
    run = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/ai/tag-suggestions")
    assert run.status_code == 200, run.text
    made = run.json()["suggestions"]
    # the highlight already has Setup, so it isn't suggested for it; the passage it sits in is pointed at the highlight
    assert all(not (s["highlight_id"] == hid and s["tag_name"] == "Setup") for s in made)

    _tag(client, ws, "Afternoon")  # a tag the highlight's own words fit
    made = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/ai/tag-suggestions").json()["suggestions"]
    aft = [s for s in made if s["tag_name"] == "Afternoon"]
    assert aft and aft[0]["highlight_id"] == hid
    r = client.post(f"/api/v1/projects/{pid}/tag-suggestions/{aft[0]['id']}/accept")
    assert r.status_code == 200 and r.json()["highlight_id"] == hid
    with SessionLocal() as db:
        assert {t.name for t in db.get(Highlight, uuid.UUID(hid)).tags} == {"Setup", "Afternoon"}
    assert client.post(f"/api/v1/projects/{pid}/tag-suggestions/{aft[0]['id']}/accept").status_code == 409


class Liar:
    """Invents words and tags; nothing it says should reach the person."""
    model, name = "liar-1", "liar"

    def generate_json(self, *, system, prompt, schema, max_tokens=16000):
        return {"suggestions": [
            {"source_id": "P1", "quote": "We will never pay for this tool.", "tag_ids": ["T1"], "why": "made up"},
            {"source_id": "P1", "quote": "The price was a shock", "tag_ids": ["T99"], "why": "no such tag"},
            {"source_id": "H7", "quote": "x", "tag_ids": ["T1"], "why": "no such highlight"},
            {"source_id": "P1", "quote": "The price was a shock", "tag_ids": ["T1", "T1"], "why": "fine"},
        ]}


def test_unverified_quotes_and_unknown_tags_are_dropped(client):
    ws, proj, tags, tid = _setup(client, "Liar")
    providers.set_provider_override(lambda db, w: Liar())
    try:
        out = client.post(f"/api/v1/projects/{proj['id']}/transcripts/{tid}/ai/tag-suggestions").json()
    finally:
        providers.set_provider_override(None)
    assert out["run"]["made"] == 1 and out["run"]["dropped"] == 3
    (s,) = out["suggestions"]
    assert s["quote"] == "The price was a shock" and s["tag_name"] in tags  # T1, whichever tag is first


class Broken:
    model, name = "broken-1", "broken"

    def generate_json(self, **kw):
        raise AIError("The AI provider said the key is wrong.", 401, help="ai-key")


def test_failures_are_recorded_and_shown(client):
    ws, proj = make_project(client, "No tags")
    pid = proj["id"]
    tid = _interview(client, pid)
    r = client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions", follow_redirects=True)
    assert "no tags yet" in r.text

    _tag(client, ws, "Pricing")
    providers.set_provider_override(lambda db, w: Broken())
    try:
        r = client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions", follow_redirects=True)
        assert "key is wrong" in r.text and "The last request didn't work" in r.text
        assert client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/ai/tag-suggestions").status_code == 401
    finally:
        providers.set_provider_override(None)
    with SessionLocal() as db:
        runs = db.scalars(select(TagSuggestionRun).where(TagSuggestionRun.transcript_id == uuid.UUID(tid))).all()
        assert [r.status for r in runs] == ["failed"] * 3
        assert all(r.error for r in runs)


def test_viewers_see_and_decide_nothing(client, new_client, fake_ai):
    ws, proj, tags, tid = _setup(client, "Roles")
    pid = proj["id"]
    client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions")
    sid = _pending(client, pid)[0]["id"]
    vi, ed = new_client(), new_client()
    join(ws["id"], vi.email, "viewer")
    join(ws["id"], ed.email, "editor")

    assert 'id="suggestions"' not in vi.get(f"/p/{pid}/t/{tid}").text
    assert vi.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions").status_code == 403
    assert vi.post(f"/p/{pid}/tag-suggestions/{sid}/accept").status_code == 403
    assert vi.get(f"/api/v1/projects/{pid}/tag-suggestions").status_code == 403
    assert vi.get(f"/p/{pid}/suggestions").status_code == 403

    page = ed.get(f"/p/{pid}/suggestions").text
    assert "Call with Mina" in page and "Accept" in page
    r = ed.post(f"/p/{pid}/tag-suggestions/{sid}/accept?next=/p/{pid}/suggestions", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/p/{pid}/suggestions")
    # only owners turn on suggestions for new interviews
    assert ed.post(f"/w/{ws['slug']}/tag-suggestions", data={"on": "1"}).status_code == 403
    assert ed.put(f"/api/v1/workspaces/{ws['id']}/tag-suggestions", json={"new_interviews": True}).status_code == 403


def test_private_project_suggestions_stay_hidden(client, new_client, fake_ai):
    ws, proj, tags, tid = _setup(client, "Private")
    pid = proj["id"]
    client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions")
    sid = _pending(client, pid)[0]["id"]
    assert client.post(f"/p/{pid}/private").status_code in (200, 303)
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    assert ed.get(f"/api/v1/projects/{pid}/tag-suggestions").status_code == 404
    assert ed.post(f"/p/{pid}/tag-suggestions/{sid}/accept").status_code == 404
    other_ws, other = make_project(client, "Elsewhere")
    assert client.post(f"/p/{other['id']}/tag-suggestions/{sid}/accept").status_code == 404


def test_new_interviews_when_the_owner_turns_it_on(client, fake_ai):
    ws, proj, tags, tid = _setup(client, "Auto")
    pid = proj["id"]
    with SessionLocal() as db:  # off by default: a new interview queues nothing
        assert db.scalar(select(TagSuggestionRun).where(TagSuggestionRun.project_id == uuid.UUID(pid))) is None
    assert "Suggested tags on new interviews" in client.get(f"/w/{ws['slug']}/ai-settings").text

    r = client.post(f"/w/{ws['slug']}/tag-suggestions", data={"on": "1"}, follow_redirects=True)
    assert "New interviews now get tag suggestions" in r.text
    assert client.get(f"/api/v1/workspaces/{ws['id']}/tag-suggestions").json() == {"new_interviews": True}
    tid2 = _interview(client, pid, title="Second call")
    with SessionLocal() as db:
        run = db.scalar(select(TagSuggestionRun).where(TagSuggestionRun.transcript_id == uuid.UUID(tid2)))
        assert run.status == "queued" and run.trigger == "new_interview"
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "tag_suggestions.settings",
                                                  AuditEvent.workspace_id == uuid.UUID(ws["id"])))
        assert tag_suggest.run_due(db) >= 1
        db.expire_all()
        assert db.get(TagSuggestionRun, run.id).status == "done"
    assert {s["tag_name"] for s in _pending(client, pid, tid2)} == {"Pricing", "Setup"}
    assert "automatic, for a new interview" in client.get(f"/p/{pid}/t/{tid2}").text

    # turned off before its turn: a queued run is not sent
    tid3 = _interview(client, pid, title="Third call")
    assert client.put(f"/api/v1/workspaces/{ws['id']}/tag-suggestions",
                      json={"new_interviews": False}).json() == {"new_interviews": False}
    with SessionLocal() as db:
        tag_suggest.run_due(db)
        run = db.scalar(select(TagSuggestionRun).where(TagSuggestionRun.transcript_id == uuid.UUID(tid3)))
        assert run.status == "failed" and "turned off" in run.error
        _interview(client, pid, title="Fourth call")
        assert db.scalar(select(TagSuggestionRun).where(TagSuggestionRun.status == "queued")) is None


def test_reject_all_and_edited_interview(client, fake_ai):
    ws, proj, tags, tid = _setup(client, "Edited")
    pid = proj["id"]
    client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions")
    price = next(s for s in _pending(client, pid) if s["tag_name"] == "Pricing")
    with SessionLocal() as db:  # words added before the quote: it is found again where it is now
        t = db.get(Transcript, uuid.UUID(tid))
        t.body = "Interviewer: Thanks for joining.\n" + t.body
        db.commit()
    r = client.post(f"/api/v1/projects/{pid}/tag-suggestions/{price['id']}/accept")
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        h = db.get(Highlight, uuid.UUID(r.json()["highlight_id"]))
        assert h.text == "The price was a shock for our team."

    r = client.post(f"/p/{pid}/t/{tid}/tag-suggestions/reject-all", follow_redirects=True)
    assert "Rejected 2 suggestions." in r.text and _pending(client, pid) == []
    with SessionLocal() as db:
        assert db.scalar(select(TagSuggestion).where(TagSuggestion.transcript_id == uuid.UUID(tid),
                                                     TagSuggestion.status == "rejected")) is not None


def test_redaction_reaches_suggestions(client, fake_ai):
    """Redacted words go from suggestions too: waiting ones are dropped, decided ones keep their place."""
    ws, proj = make_project(client, "Redact")
    pid = proj["id"]
    _tag(client, ws, "Pricing")
    _tag(client, ws, "Billing")
    body = ("Jane: The price is fine, call me at 415-555-0134 about it.\n"
            "Jane: Billing went to jane.doe@example.com every month.\n")
    tid = _interview(client, pid, body=body)
    client.post(f"/p/{pid}/t/{tid}/ai/tag-suggestions")
    got = {s["tag_name"]: s for s in _pending(client, pid)}
    client.post(f"/p/{pid}/tag-suggestions/{got['Billing']['id']}/reject")
    pv = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/redaction/preview",
                     json={"kinds": ["phone", "email"]}).json()
    r = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/redaction",
                    json={"kinds": ["phone", "email"], "values": [f["key"] for f in pv["findings"]],
                          "fingerprint": pv["fingerprint"]})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        rows = db.scalars(select(TagSuggestion).where(TagSuggestion.transcript_id == uuid.UUID(tid))).all()
        t = db.get(Transcript, uuid.UUID(tid))
        assert [s.status for s in rows] == ["rejected"]  # the waiting Pricing one is gone
        assert "jane.doe@" not in rows[0].quote and rows[0].quote == t.body[rows[0].start_offset:rows[0].end_offset]

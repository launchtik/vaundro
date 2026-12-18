"""Version history for interviews (transcripts) and tags (app/versions.py, app/history_web.py), master plan step 66.

A transcript's versions keep its text, details and line times; putting one back moves each highlight and each AI
citation onto the same words in that text, or marks it changed where the words aren't there. A tag's versions keep
its name, colour, description and which highlights carry it; restoring one only touches projects the person can see.
"""
import uuid

from sqlalchemy import select, text

from app import versions
from app.db import SessionLocal
from app.models import AIResult, AuditEvent, Highlight, Tag, TagVersion, Transcript, TranscriptVersion
from tests.helpers import make_project, signed_in_client
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan
from tests.test_versions import _age, _versions

BODY = "Setup took three weeks because nobody owned the import.\nPricing was fine for us, honestly."
QUOTE = "Pricing was fine for us"


def _study(client):
    ws, proj = make_project(client, "Interview history")
    pid = proj["id"]
    tid = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Mina", "body": BODY}).json()["id"]
    s = BODY.index("Setup took three weeks")
    hid = client.post(f"/api/v1/projects/{pid}/highlights",
                      json={"transcript_id": tid, "start_offset": s, "end_offset": s + 22}).json()["id"]
    return ws, pid, tid, hid


def _cite(pid, tid):
    a = BODY.index(QUOTE)
    with SessionLocal() as db:
        r = AIResult(project_id=uuid.UUID(pid), kind="answer", question="How was pricing?", provider="test", model="t",
                     result={"answer": "Fine.", "citations": [{"transcript_id": tid, "quote": QUOTE,
                                                               "start_offset": a, "end_offset": a + len(QUOTE)}]})
        db.add(r)
        db.commit()
        return r.id


def _rewrite(tid, hid, body):
    """Change the text the way a correction does: the body, and the highlight moved or unpinned with it."""
    with SessionLocal() as db:
        versions.note_actor(db, None)
        t = db.get(Transcript, uuid.UUID(tid))
        t.body = body
        h = db.get(Highlight, uuid.UUID(hid))
        h.start_offset = h.end_offset = None
        db.commit()


def test_transcript_history_and_restore_put_highlights_and_citations_back(client):
    ws, pid, tid, hid = _study(client)
    rid = _cite(pid, tid)
    first = _versions(TranscriptVersion, "transcript_id", tid)
    assert len(first) == 1 and first[0].snapshot["item"]["body"] == BODY
    _age("transcript_versions", "transcript_id", tid)
    _rewrite(tid, hid, "Intro.\nSetup was quick.\nPricing hurt.")
    vs = _versions(TranscriptVersion, "transcript_id", tid)
    assert len(vs) == 2 and vs[-1].snapshot["item"]["body"].startswith("Intro.")

    page = client.get(f"/p/{pid}/t/{tid}")
    assert f"/p/{pid}/t/{tid}/history" in page.text
    hist = client.get(f"/p/{pid}/t/{tid}/history")
    assert hist.status_code == 200 and "Text changed" in hist.text
    view = client.get(f"/p/{pid}/t/{tid}/history/{first[0].id}")
    assert view.status_code == 200 and "Setup took three weeks" in view.text

    r = client.post(f"/p/{pid}/t/{tid}/history/{first[0].id}/restore", follow_redirects=True)
    assert r.status_code == 200 and "Restored the version saved" in r.text
    with SessionLocal() as db:
        t = db.get(Transcript, uuid.UUID(tid))
        assert t.body == BODY
        h = db.get(Highlight, uuid.UUID(hid))
        assert BODY[h.start_offset:h.end_offset] == "Setup took three weeks"
        c = db.get(AIResult, rid).result["citations"][0]
        assert BODY[c["start_offset"]:c["end_offset"]] == QUOTE and not c.get("edited")
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "transcript.version_restored",
                                                  AuditEvent.target == "Mina")) is not None
        # looking at an old version of the text is a read of the interview
        assert db.execute(text("SELECT count(*) FROM transcript_views WHERE transcript_id = :t"),
                          {"t": tid}).scalar() >= 1
    vs = _versions(TranscriptVersion, "transcript_id", tid)
    assert vs[-1].note.startswith("Restored the version saved")
    assert any(v.snapshot["item"]["body"].startswith("Intro.") for v in vs)  # the restore can be undone


def test_restoring_a_text_without_the_quoted_words_marks_citations_changed(client):
    ws, pid, tid, hid = _study(client)
    _age("transcript_versions", "transcript_id", tid)
    _rewrite(tid, hid, "Only a short line now.")
    short = _versions(TranscriptVersion, "transcript_id", tid)[-1]
    _age("transcript_versions", "transcript_id", tid)
    _rewrite(tid, hid, BODY)
    rid = _cite(pid, tid)
    r = client.post(f"/p/{pid}/t/{tid}/history/{short.id}/restore", follow_redirects=True)
    assert r.status_code == 200 and "Restored the version saved" in r.text
    with SessionLocal() as db:
        assert db.get(AIResult, rid).result["citations"][0]["edited"] is True
        h = db.get(Highlight, uuid.UUID(hid))
        assert h.start_offset is None and h.text  # the quote is kept, its place is gone


def test_transcript_history_is_for_project_members_and_editors_restore(app, client):
    ws, pid, tid, hid = _study(client)
    v = _versions(TranscriptVersion, "transcript_id", tid)[0]
    viewer = signed_in_client(app)
    add_member(client, ws, viewer.email, "viewer")
    assert viewer.get(f"/p/{pid}/t/{tid}/history").status_code == 200
    assert viewer.post(f"/p/{pid}/t/{tid}/history/{v.id}/restore", follow_redirects=False).status_code == 403
    stranger = signed_in_client(app)
    assert stranger.get(f"/p/{pid}/t/{tid}/history/{v.id}").status_code == 404


def test_tag_history_and_restore_bring_back_name_and_tagging(client):
    ws, pid, tid, hid = _study(client)
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Onboarding"}).json()
    r = client.put(f"/api/v1/projects/{pid}/highlights/{hid}/tags/{tag['id']}")
    assert r.status_code == 200, r.text
    _age("tag_versions", "tag_id", tag["id"])
    old = _versions(TagVersion, "tag_id", tag["id"])[-1]
    assert [h["id"] for h in old.snapshot["highlights"]] == [hid]

    with SessionLocal() as db:
        versions.note_actor(db, None)
        db.get(Tag, uuid.UUID(tag["id"])).name = "Setup"
        db.commit()
    client.delete(f"/api/v1/projects/{pid}/highlights/{hid}/tags/{tag['id']}")

    page = client.get(f"/w/{ws['slug']}/tags/{tag['id']}/history")
    assert page.status_code == 200
    assert "Renamed from “Onboarding” to “Setup”" in page.text and "1 highlight untagged" in page.text
    view = client.get(f"/w/{ws['slug']}/tags/{tag['id']}/history/{old.id}")
    assert view.status_code == 200 and "Onboarding" in view.text and "Setup took three weeks" in view.text

    r = client.post(f"/w/{ws['slug']}/tags/{tag['id']}/history/{old.id}/restore", follow_redirects=True)
    assert r.status_code == 200 and "Restored the version saved" in r.text
    with SessionLocal() as db:
        t = db.get(Tag, uuid.UUID(tag["id"]))
        assert t.name == "Onboarding"
        assert [x.id for x in db.get(Highlight, uuid.UUID(hid)).tags] == [t.id]
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "tag.version_restored")) is not None


def test_tag_restore_that_clashes_with_another_name_says_so(client):
    ws, pid, tid, hid = _study(client)
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Pricing"}).json()
    _age("tag_versions", "tag_id", tag["id"])
    old = _versions(TagVersion, "tag_id", tag["id"])[-1]
    client.patch(f"/api/v1/workspaces/{ws['id']}/tags/{tag['id']}", json={"name": "Cost"})
    client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Pricing"})
    r = client.post(f"/w/{ws['slug']}/tags/{tag['id']}/history/{old.id}/restore", follow_redirects=True)
    assert "Not restored" in r.text
    with SessionLocal() as db:
        assert db.get(Tag, uuid.UUID(tag["id"])).name == "Cost"


def test_tag_restore_leaves_private_projects_alone(app, client):
    ws, pid, tid, hid = _study(client)
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Secret"}).json()
    stid = client.post(f"/api/v1/projects/{secret['id']}/transcripts", json={"title": "S", "body": BODY}).json()["id"]
    shid = client.post(f"/api/v1/projects/{secret['id']}/highlights",
                       json={"transcript_id": stid, "start_offset": 0, "end_offset": 5}).json()["id"]
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Shared"}).json()
    _age("tag_versions", "tag_id", tag["id"])
    old = _versions(TagVersion, "tag_id", tag["id"])[-1]  # no highlights then
    client.put(f"/api/v1/projects/{pid}/highlights/{hid}/tags/{tag['id']}")
    client.put(f"/api/v1/projects/{secret['id']}/highlights/{shid}/tags/{tag['id']}")
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    editor = signed_in_client(app)
    add_member(client, ws, editor.email, "editor")
    page = editor.get(f"/w/{ws['slug']}/tags/{tag['id']}/history")
    assert page.status_code == 200 and "Secret" not in page.text
    r = editor.post(f"/w/{ws['slug']}/tags/{tag['id']}/history/{old.id}/restore", follow_redirects=True)
    assert r.status_code == 200
    with SessionLocal() as db:
        assert db.get(Highlight, uuid.UUID(hid)).tags == []
        assert [x.name for x in db.get(Highlight, uuid.UUID(shid)).tags] == ["Shared"]  # not theirs to change


def test_starter_plan_shows_the_plan_for_interview_and_tag_history(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Starter study"}).json()["id"]
    tid = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Jo", "body": BODY}).json()["id"]
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Any"}).json()
    v = _versions(TranscriptVersion, "transcript_id", tid)[0]
    assert "Version history is on the Team plan" in client.get(f"/p/{pid}/t/{tid}/history").text
    assert client.get(f"/p/{pid}/t/{tid}/history/{v.id}").status_code == 402
    tv = _versions(TagVersion, "tag_id", tag["id"])[0]
    assert client.get(f"/w/{ws['slug']}/tags/{tag['id']}/history/{tv.id}").status_code == 402
    r = client.post(f"/w/{ws['slug']}/tags/{tag['id']}/history/{tv.id}/restore", follow_redirects=False)
    assert r.status_code in (303, 402)
    end_plan(client, ws["id"], sid, "starter")

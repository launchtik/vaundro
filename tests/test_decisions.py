"""Decision notes (app/decisions.py, app/decisions_web.py): what was decided, the evidence for and against it, the
reports it rests on, its status and its history. Owners, the Implemented status and new-evidence checks are the
"decision_tracking" plan feature."""
import io
import json
import re
import uuid
import zipfile

import pytest

from app import decisions
from app.db import SessionLocal
from app.models import Decision, DecisionEvent, Highlight, Project
from tests.helpers import make_project
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan

MINA = "Setup took three weeks because nobody owned the import. Pricing was fine for us."
BEN = "We set it up in an afternoon. The import just worked for our team."
ANON = "Honestly the import scared our finance team."


def _hl(client, pid, tid, body, phrase, tags=()):
    s = body.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase),
                          "tag_ids": list(tags)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _interview(client, pid, title, participant, body):
    r = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": title, "participant": participant, "body": body,
                                                                    "allow_duplicate": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def study(client):
    ws, proj = make_project(client, "Decision study")
    pid = proj["id"]
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Import"}).json()["id"]
    m1 = _interview(client, pid, "Mina, first call", "Mina Park", MINA)
    m2 = _interview(client, pid, "Mina, follow-up", "mina park", MINA)
    ben = _interview(client, pid, "Ben", "Ben Ito", BEN)
    anon = _interview(client, pid, "Call 4", None, ANON)
    h = {
        "slow": _hl(client, pid, m1, MINA, "Setup took three weeks", [tag]),
        "owner": _hl(client, pid, m2, MINA, "nobody owned the import"),
        "fast": _hl(client, pid, ben, BEN, "We set it up in an afternoon"),
        "scared": _hl(client, pid, anon, ANON, "the import scared our finance team"),
        "price": _hl(client, pid, m1, MINA, "Pricing was fine for us"),
    }
    _, other = make_project(client, "Someone else's study")
    oid = _interview(client, other["id"], "Elsewhere", None, BEN)
    foreign = _hl(client, other["id"], oid, BEN, "The import just worked")
    return {"ws": ws, "pid": pid, "h": h, "tag": tag, "foreign": foreign, "ben": ben, "other": other}


def _make(client, pid, title="Give every import an owner"):
    r = client.post(f"/p/{pid}/decisions", data={"title": title}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return re.search(r"/d/([0-9a-f-]{36})", r.headers["location"]).group(1)


def _add(client, pid, did, ids, stance="supports"):
    return client.post(f"/p/{pid}/d/{did}/evidence", data={"h": ids, "stance": stance}, follow_redirects=True)


def _get(did):
    with SessionLocal() as db:
        d = db.get(Decision, uuid.UUID(did))
        db.expunge(d)
        return d


def _view(pid, did, tracking=False):
    with SessionLocal() as db:
        return decisions.view(db, db.get(Project, uuid.UUID(pid)), db.get(Decision, uuid.UUID(did)), tracking)


@pytest.fixture(scope="module")
def built(client, study):
    pid, h = study["pid"], study["h"]
    did = _make(client, pid)
    r = client.post(f"/p/{pid}/d/{did}/edit", data={
        "title": "Give every import an owner", "question": "Why do new teams stall at setup?",
        "outcome": "Every new workspace gets a named import owner.",
        "rationale": "Teams that stalled had nobody owning the import.", "decided_on": "", "decided_by": ""},
        follow_redirects=False)
    assert r.status_code == 303
    _add(client, pid, did, [h["slow"], h["owner"], h["scared"]])
    _add(client, pid, did, [h["fast"]], stance="contradicts")
    return {"did": did}


# --- writing a note --------------------------------------------------------------------------------

def test_list_and_page_show_the_note(client, study, built):
    pid, did = study["pid"], built["did"]
    page = client.get(f"/p/{pid}/decisions").text
    assert "Give every import an owner" in page and "Proposed" in page
    page = client.get(f"/p/{pid}/d/{did}").text
    for words in ("Why do new teams stall at setup?", "Every new workspace gets a named import owner.",
                  "Teams that stalled had nobody owning the import.", "Setup took three weeks",
                  "We set it up in an afternoon"):
        assert words in page, words
    assert "Decisions" in client.get(f"/p/{pid}").text


def test_evidence_counts_people_not_quotes(study, built):
    dv = _view(study["pid"], built["did"])
    assert [q.text for q in dv.supports] == ["Setup took three weeks", "nobody owned the import",
                                             "the import scared our finance team"]
    assert [q.text for q in dv.contradicts] == ["We set it up in an afternoon"]
    # Mina twice (two interviews) and one unnamed caller: 3 highlights from 3 interviews, but 2 people
    assert dv.support_spread.highlights == 3 and dv.support_spread.interviews == 3
    assert dv.support_spread.participants == 2 and dv.support_spread.unnamed == 1
    assert dv.against_spread.participants == 1
    assert dv.total.participants == 3 and dv.total.highlights == 4


def test_each_quote_links_to_its_place_in_the_interview(study, built):
    dv = _view(study["pid"], built["did"])
    assert all(q.link and f"/p/{study['pid']}/t/" in q.link for q in dv.supports + dv.contradicts)


def test_titles_are_required_and_trimmed(client, study):
    pid = study["pid"]
    r = client.post(f"/p/{pid}/decisions", data={"title": "   "}, follow_redirects=True)
    assert "title" in r.text.lower()
    did = _make(client, pid, "  Drop the  annual plan  ")
    assert _get(did).title == "Drop the annual plan"


def test_a_bad_date_is_refused(client, study, built):
    pid, did = study["pid"], built["did"]
    d = _get(did)
    r = client.post(f"/p/{pid}/d/{did}/edit", data={"title": d.title, "question": d.question, "outcome": d.outcome,
                                                     "rationale": d.rationale, "decided_on": "next tuesday"},
                    follow_redirects=True)
    assert r.status_code == 200
    assert _get(did).decided_on is None


# --- evidence ------------------------------------------------------------------------------------

def test_the_same_highlight_is_not_added_twice(client, study, built):
    pid, did = study["pid"], built["did"]
    r = _add(client, pid, did, [study["h"]["slow"]], stance="contradicts")
    assert "already there" in r.text
    assert len(_view(pid, did).supports) == 3


def test_highlights_from_another_project_are_ignored(client, study, built):
    pid, did = study["pid"], built["did"]
    r = _add(client, pid, did, [study["foreign"]])
    assert "Nothing new to add" in r.text
    dv = _view(pid, did)
    assert len(dv.supports) + len(dv.contradicts) == 4


def test_evidence_changes_sides_and_is_removed(client, study):
    pid, h = study["pid"], study["h"]
    did = _make(client, pid, "Side switching")
    _add(client, pid, did, [h["price"]])
    eid = _view(pid, did).supports[0].q.id
    client.post(f"/p/{pid}/d/{did}/evidence/{eid}/contradicts")
    dv = _view(pid, did)
    assert not dv.supports and [q.text for q in dv.contradicts] == ["Pricing was fine for us"]
    client.post(f"/p/{pid}/d/{did}/evidence/{eid}/remove")
    dv = _view(pid, did)
    assert not dv.supports and not dv.contradicts
    with SessionLocal() as db:
        assert db.get(Highlight, uuid.UUID(h["price"])) is not None
    assert client.post(f"/p/{pid}/d/{did}/evidence/{uuid.uuid4()}/remove").status_code == 404


def test_the_picker_lists_project_highlights(client, study, built):
    pid, did = study["pid"], built["did"]
    page = client.get(f"/p/{pid}/d/{did}/add?stance=contradicts").text
    assert "Pricing was fine for us" in page and "The import just worked" not in page
    assert "Pricing was fine" not in client.get(f"/p/{pid}/d/{did}/add?q=afternoon").text


def test_a_deleted_highlight_keeps_its_words_and_stops_counting(client, study):
    pid = study["pid"]
    tid = _interview(client, pid, "Short call", "Ana", "The trial ended too soon.")
    hid = _hl(client, pid, tid, "The trial ended too soon.", "The trial ended too soon")
    did = _make(client, pid, "Longer trial")
    _add(client, pid, did, [hid])
    assert client.delete(f"/api/v1/projects/{pid}/highlights/{hid}").status_code in (200, 204)
    dv = _view(pid, did)
    assert [q.text for q in dv.supports] == ["The trial ended too soon"]
    assert dv.supports[0].removed and dv.removed == 1
    assert dv.support_spread.highlights == 0
    page = client.get(f"/p/{pid}/d/{did}").text
    assert "The trial ended too soon" in page and "removed" in page.lower()
    assert _get(did) is not None


# --- status and history ----------------------------------------------------------------------------

def test_deciding_fills_the_date_and_who_and_is_in_the_history(client, study):
    pid = study["pid"]
    did = _make(client, pid, "Hire a support lead")
    r = client.post(f"/p/{pid}/d/{did}/status", data={"status": "decided"}, follow_redirects=True)
    assert "Marked decided" in r.text
    d = _get(did)
    assert d.status == "decided" and d.decided_on is not None and d.decided_by
    client.post(f"/p/{pid}/d/{did}/status", data={"status": "revisited"})
    assert _get(did).status == "revisited"
    with SessionLocal() as db:
        kinds = [(e.kind, e.status) for e in db.query(DecisionEvent).filter_by(decision_id=uuid.UUID(did))
                 .order_by(DecisionEvent.created_at)]
    assert kinds == [("created", "proposed"), ("status", "decided"), ("status", "revisited")]
    assert "Revisited" in client.get(f"/p/{pid}/d/{did}").text


def test_a_decision_date_typed_by_hand_is_kept(client, study):
    pid = study["pid"]
    did = _make(client, pid, "Backdated")
    client.post(f"/p/{pid}/d/{did}/edit", data={"title": "Backdated", "decided_on": "2026-11-02",
                                                "decided_by": "Product review"})
    client.post(f"/p/{pid}/d/{did}/status", data={"status": "decided"})
    d = _get(did)
    assert str(d.decided_on) == "2026-11-02" and d.decided_by == "Product review"


def test_an_unknown_status_is_refused(client, study, built):
    pid, did = study["pid"], built["did"]
    r = client.post(f"/p/{pid}/d/{did}/status", data={"status": "shipped"}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    assert _get(did).status == "proposed"


# --- reports it rests on ---------------------------------------------------------------------------

def _report(client, pid, title):
    r = client.post(f"/p/{pid}/reports", data={"title": title}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    r = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": "Imports stall without an owner"},
                    follow_redirects=False)
    return rid, r.headers["location"].split("#f-")[1]


def test_linking_reports_and_findings(client, study):
    pid = study["pid"]
    rid, fid = _report(client, pid, "Onboarding readout")
    did = _make(client, pid, "Linked decision")
    assert f"r:{rid}" in client.get(f"/p/{pid}/d/{did}").text
    client.post(f"/p/{pid}/d/{did}/links", data={"to": f"r:{rid}"})
    client.post(f"/p/{pid}/d/{did}/links", data={"to": f"f:{fid}"})
    r = client.post(f"/p/{pid}/d/{did}/links", data={"to": f"r:{rid}"}, follow_redirects=True)
    assert "already" in r.text.lower()
    dv = _view(pid, did)
    assert [ln.href for ln in dv.links] == [f"/p/{pid}/r/{rid}", f"/p/{pid}/r/{rid}#f-{fid}"]
    report_page = client.get(f"/p/{pid}/r/{rid}").text
    assert "Decisions based on this report" in report_page and "Linked decision" in report_page

    # the finding goes, then the report: the note keeps the titles and marks them removed
    client.post(f"/p/{pid}/r/{rid}/findings/{fid}/delete")
    dv = _view(pid, did)
    assert [ln.removed for ln in dv.links] == [False, True]
    client.post(f"/p/{pid}/r/{rid}/delete")
    dv = _view(pid, did)
    assert all(ln.removed and ln.href is None for ln in dv.links)
    assert "Onboarding readout" in client.get(f"/p/{pid}/d/{did}").text


def test_a_report_from_another_project_cannot_be_linked(client, study):
    pid = study["pid"]
    rid, _ = _report(client, study["other"]["id"], "Not yours")
    did = _make(client, pid, "No foreign links")
    client.post(f"/p/{pid}/d/{did}/links", data={"to": f"r:{rid}"})
    assert _view(pid, did).links == []
    r = client.post(f"/p/{pid}/d/{did}/links", data={"to": "javascript:alert(1)"}, follow_redirects=True)
    assert "Pick a report" in r.text


# --- access ----------------------------------------------------------------------------------------

def test_viewers_read_but_cannot_change(client, new_client, study, built):
    pid, did = study["pid"], built["did"]
    viewer, outsider = new_client(), new_client()
    add_member(client, study["ws"], viewer.email, "viewer")
    page = viewer.get(f"/p/{pid}/d/{did}")
    assert page.status_code == 200 and f'action="/p/{pid}/d/{did}/edit"' not in page.text
    assert viewer.get(f"/p/{pid}/decisions").status_code == 200
    assert viewer.post(f"/p/{pid}/decisions", data={"title": "Mine"}).status_code == 403
    for path in ("edit", "status", "delete", "evidence", "links"):
        assert viewer.post(f"/p/{pid}/d/{did}/{path}", data={}).status_code == 403, path
    assert viewer.get(f"/p/{pid}/d/{did}/add").status_code == 403
    for path in (f"/p/{pid}/decisions", f"/p/{pid}/d/{did}"):
        assert outsider.get(path).status_code == 404, path


def test_a_decision_from_another_project_is_not_found(client, study, built):
    assert client.get(f"/p/{study['other']['id']}/d/{built['did']}").status_code == 404
    assert client.get(f"/p/{study['pid']}/d/{uuid.uuid4()}").status_code == 404


def test_deleting_a_note_keeps_the_highlights_and_is_logged(client, study):
    pid = study["pid"]
    did = _make(client, pid, "Throwaway decision")
    _add(client, pid, did, [study["h"]["price"]])
    r = client.post(f"/p/{pid}/d/{did}/delete", follow_redirects=True)
    assert "Decision note deleted" in r.text
    with SessionLocal() as db:
        assert db.get(Decision, uuid.UUID(did)) is None
        assert db.get(Highlight, uuid.UUID(study["h"]["price"])) is not None
    assert "Decision note deleted" in client.get(f"/w/{study['ws']['slug']}/audit").text


def test_decisions_are_in_the_workspace_export(client, study, built):
    r = client.get(f"/w/{study['ws']['slug']}/export")
    assert r.status_code == 200, r.text[:200]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    pj = next(n for n in z.namelist() if n.endswith("project.json") and "Decision" in n)
    row = next(x for x in json.loads(z.read(pj))["decisions"] if x["id"] == built["did"])
    assert row["outcome"] == "Every new workspace gets a named import owner."
    assert {e["stance"] for e in row["evidence"]} == {"supports", "contradicts"}
    assert row["history"][0]["kind"] == "created"


# --- tracking (Team and Business; everything when self-hosted) --------------------------------------

def test_owner_and_implemented_when_self_hosted(client, new_client, study):
    pid = study["pid"]
    did = _make(client, pid, "Ship the import wizard")
    editor = new_client()
    add_member(client, study["ws"], editor.email, "editor")
    page = client.get(f"/p/{pid}/d/{did}").text
    assert editor.email.split("@")[0] in page
    with SessionLocal() as db:
        from app.models import User
        uid = db.query(User).filter_by(email=editor.email).one().id
    client.post(f"/p/{pid}/d/{did}/owner", data={"owner": str(uid)})
    assert _get(did).owner_id == uid
    client.post(f"/p/{pid}/d/{did}/owner", data={"owner": str(uuid.uuid4())})
    assert _get(did).owner_id == uid  # not a member: refused
    client.post(f"/p/{pid}/d/{did}/status", data={"status": "implemented"})
    assert _get(did).status == "implemented"
    client.post(f"/p/{pid}/d/{did}/owner", data={"owner": ""})
    assert _get(did).owner_id is None


def test_new_evidence_shows_matching_highlights_until_checked(client, study):
    pid, h, tag = study["pid"], study["h"], study["tag"]
    did = _make(client, pid, "Watch for import pain")
    _add(client, pid, did, [h["slow"]])  # tagged "Import"
    assert _view(pid, did, tracking=True).new_evidence == []
    later = _hl(client, pid, study["ben"], BEN, "The import just worked for our team", [tag])
    untagged = _hl(client, pid, study["ben"], BEN, "our team")
    dv = _view(pid, did, tracking=True)
    assert [str(x.id) for x in dv.new_evidence] == [later] and dv.new_total == 1
    assert untagged not in [str(x.id) for x in dv.new_evidence]
    assert "1 new" in client.get(f"/p/{pid}/decisions").text
    assert "The import just worked for our team" in client.get(f"/p/{pid}/d/{did}").text
    client.post(f"/p/{pid}/d/{did}/checked")
    assert _view(pid, did, tracking=True).new_evidence == []
    # adding it as evidence also takes it off the list
    _add(client, pid, did, [later], stance="contradicts")
    assert [q.text for q in _view(pid, did).contradicts] == ["The import just worked for our team"]


def test_starter_keeps_basic_notes_and_refuses_tracking(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Starter study"}).json()["id"]
    did = _make(client, pid, "Basic note")
    r = client.post(f"/p/{pid}/d/{did}/status", data={"status": "decided"}, follow_redirects=True)
    assert "Marked decided" in r.text and _get(did).status == "decided"
    for path, data in (("status", {"status": "implemented"}), ("owner", {"owner": ""}), ("checked", {})):
        r = client.post(f"/p/{pid}/d/{did}/{path}", data=data, follow_redirects=False)
        assert r.status_code == 303 and "Not+saved" in r.headers["location"].replace("%20", "+"), path
    assert _get(did).status == "decided"
    page = client.get(f"/p/{pid}/d/{did}").text
    assert "come with the Team plan" in page
    end_plan(client, ws["id"], sid, "starter")


def test_team_plan_allows_tracking(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Team study"}).json()["id"]
    did = _make(client, pid, "Tracked note")
    client.post(f"/p/{pid}/d/{did}/status", data={"status": "implemented"})
    assert _get(did).status == "implemented"
    end_plan(client, ws["id"], sid, "team")

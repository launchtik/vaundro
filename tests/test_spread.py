"""Participant counts beside highlight counts (app/spread.py), so one vocal participant can't pass for many."""
import asyncio
import uuid

import pytest
from fastmcp import Client

from app import spread
from app.db import SessionLocal
from app.models import AIResult, Highlight
from app.spread import Spread, from_interviews, participant_key
from tests.helpers import make_project


# --- counting rules, no database ------------------------------------------------------------------------------

def test_participant_names_compare_without_case_or_extra_spaces():
    a, b = uuid.uuid4(), uuid.uuid4()
    assert participant_key(a, "Mina Park") == participant_key(b, "  mina   PARK ")
    assert participant_key(a, "Mina Park") != participant_key(b, "Mina Parker")


def test_an_unnamed_interview_counts_as_one_person_of_its_own():
    a, b = uuid.uuid4(), uuid.uuid4()
    assert participant_key(a, None) != participant_key(b, "")
    assert participant_key(a, None) == participant_key(a, "   ")
    assert participant_key(None, "Mina") is None  # a quote with no interview has no participant


def test_from_interviews_counts_each_interview_once():
    a, b, c, d = (uuid.uuid4() for _ in range(4))
    s = from_interviews([(a, "Mina"), (a, "Mina"), (b, "mina"), (c, None), (d, "Ben"), (None, None)], highlights=9,
                        unlinked=1)
    assert (s.highlights, s.interviews, s.participants, s.unnamed, s.unlinked) == (9, 4, 3, 1, 1)


def test_labels_read_as_plain_counts():
    assert Spread(17, 8, 6).label == "17 highlights · 8 interviews · 6 participants"
    assert Spread(1, 1, 1).label == "1 highlight · 1 interview · 1 participant"
    assert Spread(1200, 2, 2).label.startswith("1,200 highlights")
    assert Spread(3, 2, 2).people == "2 interviews · 2 participants"
    assert Spread(5, 3, 3).note == ""
    assert Spread(5, 3, 3, unnamed=1).note == ("1 interview has no participant name, so it counts as a different "
                                              "person.")
    assert "2 interviews have no participant name, so each counts" in Spread(5, 3, 3, unnamed=2).note
    assert Spread(5, 3, 3, unlinked=2).note == "2 highlights aren’t linked to an interview."


# --- in the app -----------------------------------------------------------------------------------------------

def _hl(client, pid, tid, body, phrase, tag_ids=()):
    s = body.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights", json={
        "transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase), "tag_ids": list(tag_ids)})
    assert r.status_code == 201, r.text
    return r.json()


VOCAL = ("Pricing is too expensive for us. The price jumped last year. Honestly the cost is the problem. "
         "We pay too much. Every renewal the price goes up.")


@pytest.fixture(scope="module")
def study(client):
    """One talkative participant (Mina, two interviews, five quotes) against two others, plus a quote with no
    interview: 'Pricing' has 7 highlights, 4 interviews, 3 participants."""
    ws, proj = make_project(client, "Spread study")
    wid, pid = ws["id"], proj["id"]
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Pricing"}).json()
    quiet = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Onboarding", "project_id": pid}).json()

    def interview(title, participant, body):
        return client.post(f"/api/v1/projects/{pid}/transcripts",
                           json={"title": title, "participant": participant, "body": body}).json()

    m1 = interview("Mina, first call", "Mina Park", VOCAL)
    m2 = interview("Mina, follow-up", "mina  park", "The price is still too expensive. Price matters most.")
    ben = interview("Ben", "Ben Ito", "Price is fine but onboarding took a week.")
    anon = interview("Call 4", None, "The price surprised our finance team.")
    for phrase in ("Pricing is too expensive for us", "The price jumped last year", "the cost is the problem"):
        _hl(client, pid, m1["id"], VOCAL, phrase, [tag["id"]])
    for phrase in ("The price is still too expensive", "Price matters most"):
        _hl(client, pid, m2["id"], "The price is still too expensive. Price matters most.", phrase, [tag["id"]])
    _hl(client, pid, ben["id"], "Price is fine but onboarding took a week.", "Price is fine", [tag["id"]])
    _hl(client, pid, ben["id"], "Price is fine but onboarding took a week.", "onboarding took a week", [quiet["id"]])
    _hl(client, pid, anon["id"], "The price surprised our finance team.", "The price surprised our finance team",
        [tag["id"]])
    with SessionLocal() as db:  # a Dovetail CSV quote that matched no transcript
        from app.models import Tag
        h = Highlight(project_id=uuid.UUID(pid), text="Too pricey", source="dovetail_csv",
                      note="Participant: Someone")
        h.tags = [db.get(Tag, uuid.UUID(tag["id"]))]
        db.add(h)
        db.commit()
    return {"wid": wid, "pid": pid, "slug": ws["slug"], "tag": tag, "quiet": quiet,
            "interviews": {"mina1": m1, "mina2": m2, "ben": ben, "anon": anon}}


def test_tag_spread_counts_people_not_quotes(study):
    with SessionLocal() as db:
        by_tag = spread.by_tag(db, uuid.UUID(study["wid"]))
    s = by_tag[uuid.UUID(study["tag"]["id"])]
    # 8 highlights: 7 from interviews + the unlinked import. Mina's two interviews are one person.
    assert (s.highlights, s.interviews, s.participants, s.unnamed, s.unlinked) == (8, 4, 3, 1, 1)
    q = by_tag[uuid.UUID(study["quiet"]["id"])]
    assert (q.highlights, q.interviews, q.participants) == (1, 1, 1)


def test_tags_api_returns_interview_and_participant_counts(client, study):
    tags = {t["name"]: t for t in client.get(f"/api/v1/workspaces/{study['wid']}/tags").json()}
    assert (tags["Pricing"]["highlight_count"], tags["Pricing"]["interview_count"],
            tags["Pricing"]["participant_count"]) == (8, 4, 3)
    empty = client.post(f"/api/v1/workspaces/{study['wid']}/tags", json={"name": "Nothing yet"}).json()
    listed = {t["id"]: t for t in client.get(f"/api/v1/workspaces/{study['wid']}/tags").json()}
    assert (listed[empty["id"]]["interview_count"], listed[empty["id"]]["participant_count"]) == (0, 0)
    client.delete(f"/api/v1/workspaces/{study['wid']}/tags/{empty['id']}")


def test_project_and_workspace_tag_lists_show_the_spread(client, study):
    page = client.get(f"/p/{study['pid']}").text
    assert "8 highlights · 4 interviews · 3 participants" in page
    assert "1 highlight · 1 interview · 1 participant" in page
    assert "1 interview has no participant name" in page  # explained on hover
    assert "8 highlights · 4 interviews · 3 participants" in client.get(f"/w/{study['slug']}").text


def test_a_filtered_highlights_page_says_who_it_comes_from(client, study):
    page = client.get(f"/p/{study['pid']}/highlights", params={"tag": study["tag"]["id"]}).text
    assert "<strong>8 highlights · 4 interviews · 3 participants</strong>" in page
    assert "1 highlight isn’t linked to an interview" in page
    ws_page = client.get(f"/w/{study['slug']}/highlights", params={"tag": study["tag"]["id"]}).text
    assert "8 highlights · 4 interviews · 3 participants" in ws_page
    # the chips keep their short count, with the spread on hover
    assert 'title="8 highlights · 4 interviews · 3 participants"' in page
    # no tag chosen: nothing to sum up
    assert "spread-line" not in client.get(f"/p/{study['pid']}/highlights").text


def test_search_counts_participants_behind_the_matches(client, study):
    page = client.get(f"/p/{study['pid']}/search", params={"q": "price"}).text
    assert "across 4 interviews" in page and "· 3 participants" in page


def test_ai_themes_and_answers_show_their_spread(client, study):
    pid = uuid.UUID(study["pid"])
    iv = study["interviews"]
    with SessionLocal() as db:
        ids = [str(h.id) for h in db.query(Highlight).filter(Highlight.project_id == pid,
                                                              Highlight.transcript_id.isnot(None)).all()
               if "onboarding" not in h.text]
        db.add(AIResult(project_id=pid, kind="themes", provider="fake", model="fake",
                        result={"highlight_count": len(ids), "themes": [
                            {"name": "Price pressure", "description": "Price comes up.",
                             "highlights": [{"id": i, "text": "x", "transcript_id": None} for i in ids]}]}))
        db.add(AIResult(project_id=pid, kind="answer", provider="fake", model="fake", question="Is price a problem?",
                        result={"question": "Is price a problem?", "answer": "Yes [1][2][3].", "scope": {
                            "transcripts_used": 4, "transcripts_total": 4}, "citations": [
                            {"n": 1, "quote": "a", "transcript_id": iv["mina1"]["id"], "start_ms": None, "verified": True},
                            {"n": 2, "quote": "b", "transcript_id": iv["mina2"]["id"], "start_ms": None, "verified": True},
                            {"n": 3, "quote": "c", "transcript_id": iv["ben"]["id"], "start_ms": None, "verified": False}]}))
        db.commit()
    page = client.get(f"/p/{study['pid']}/ai").text
    assert "7 highlights · 4 interviews · 3 participants" in page
    # two verified quotes, both Mina's: two interviews, one person; the unverified one isn't counted
    assert "Quoted from 2 interviews · 1 participant" in page


def test_mcp_list_tags_has_the_spread(study, mcp_token):
    from app.mcp_server import mcp

    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool("list_tags", {"project_id": study["pid"]})).data
    tags = {t["name"]: t for t in asyncio.run(go())["tags"]}
    assert (tags["Pricing"]["highlights"], tags["Pricing"]["interviews"], tags["Pricing"]["participants"]) == (8, 4, 3)


def test_hidden_projects_are_left_out_of_the_spread(study):
    with SessionLocal() as db:
        s = spread.by_tag(db, uuid.UUID(study["wid"]), hidden=[uuid.UUID(study["pid"])])
    assert uuid.UUID(study["tag"]["id"]) not in s

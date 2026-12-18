"""Sensitive information redaction (app/redaction.py, app/redaction_web.py, master plan step 68).

Nothing changes until a person ticks values and confirms; the confirmed values go from the interview and from its
copies (highlights, version history, report quotes, AI results, the recycle bin), so they don't linger in search or a
restore. The activity log never holds the values.
"""
import re
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from app import redaction
from app.db import SessionLocal
from app.models import AIResult, AuditEvent, Highlight, RedactionRules, Transcript, TranscriptVersion
from tests.helpers import make_project, signed_in_client
from tests.test_auth import add_member
from tests.test_recycle_bin import _report

BODY = ("Interviewer: Thanks for joining. Could you introduce yourself?\n"
        "Jane Doe: Sure, my name is Jane Doe. You can email me at jane.doe@example.com or call 415-555-0134.\n"
        "Jane Doe: Our office is at 221 Baker Street, NW1 6XU. Pricing was fine for us, honestly.\n"
        "Interviewer: And billing?\n"
        "Jane Doe: We paid with card 4111 1111 1111 1111 on 2024-03-05, about $1,200 a year since 2019.\n"
        "Jane Doe: Acme Corp handled the rollout. Ask Mr Smith about it.\n")


def fake(body=BODY, title="Call with Jane Doe", participant="Jane Doe", segments=None):
    return SimpleNamespace(title=title, participant=participant, body=body, segments=segments)


def _by_kind(findings):
    out = {}
    for f in findings:
        out.setdefault(f.kind, set()).add(f.value)
    return out


# --- finding ---------------------------------------------------------------------------------------------------------

def test_detect_finds_common_details_and_leaves_dates_and_money():
    found = redaction.detect(fake(), list(redaction.BUILT_IN))
    kinds = _by_kind(found)
    assert kinds["email"] == {"jane.doe@example.com"}
    assert kinds["phone"] == {"415-555-0134"}
    assert "221 Baker Street" in kinds["address"] and "NW1 6XU" in kinds["address"]
    assert kinds["payment"] == {"4111 1111 1111 1111"}
    assert {"Jane Doe", "Smith"} <= kinds["name"]
    values = {f.value for f in found}
    for fine in ("2024-03-05", "1,200", "2019", "Interviewer", "Pricing"):
        assert not any(fine in v for v in values), fine
    labels = {f.value: f.label for f in found}
    assert labels["jane.doe@example.com"] == "[email]" and labels["4111 1111 1111 1111"] == "[card number]"
    assert labels["Jane Doe"] == "[name 1]" and labels["Smith"] == "[name 2]"


def test_cards_and_ibans_need_their_check_digits():
    t = fake(body="Card 4111 1111 1111 1112 and IBAN GB82 WEST 1234 5698 7654 32, not GB00 WEST 1234 5698 7654 32.",
             title="x", participant=None)
    kinds = _by_kind(redaction.detect(t, ["payment"]))
    assert kinds.get("payment") == {"GB82 WEST 1234 5698 7654 32"}


def test_only_chosen_kinds_and_terms():
    t = fake()
    kinds = _by_kind(redaction.detect(t, ["email"], terms=["acme corp"]))
    assert set(kinds) == {"email", "term"} and kinds["term"] == {"acme corp"}
    terms = [f for f in redaction.detect(t, [], terms=["acme corp"]) if f.kind == "term"]
    assert terms[0].label == "[redacted]" and terms[0].count == 1
    with pytest.raises(redaction.RedactionError):
        redaction.parse_terms("\n".join(f"t{i}" for i in range(redaction.MAX_TERMS + 1)))
    with pytest.raises(redaction.RedactionError):
        redaction.parse_terms("x")


def test_replacing_moves_positions_and_timed_lines():
    body = "Jane Doe: email jane@example.com now.\nBob: ok."
    segs = [{"speaker": "Jane Doe", "start": 0, "end": 1000, "text": "email jane@example.com now.",
             "offset": 10, "length": 27},
            {"speaker": "Bob", "start": 1000, "end": 2000, "text": "ok.", "offset": 43, "length": 3}]
    assert body[10:37] == "email jane@example.com now." and body[43:46] == "ok."
    t = fake(body=body, title="t", participant=None, segments=segs)
    found = [f for f in redaction.detect(t, ["email", "name"]) if f.value in ("jane@example.com", "Jane Doe")]
    r = redaction.Replacer(found)
    new, m = r.text(body)
    assert new == "[name 1]: email [email] now.\nBob: ok."
    out = redaction._remap_segments(r, segs, m, new)
    assert out[0]["speaker"] == "[name 1]" and new[out[0]["offset"]:out[0]["offset"] + out[0]["length"]] == out[0]["text"]
    assert new[out[1]["offset"]:out[1]["offset"] + out[1]["length"]] == "ok."


# --- the pages ---------------------------------------------------------------------------------------------------------

def _study(client):
    ws, proj = make_project(client, "Redaction study")
    pid = proj["id"]
    tid = client.post(f"/api/v1/projects/{pid}/transcripts",
                      json={"title": "Call with Jane Doe", "participant": "Jane Doe", "body": BODY}).json()["id"]
    return ws, pid, tid


def _hl(client, pid, tid, phrase):
    s = BODY.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _form(page: str) -> dict:
    """The confirm form on the Redact page, as it would be sent with everything left ticked."""
    form = page[page.index('class="redact-form"'):]
    data = {"kinds": re.findall(r'name="kinds" value="([^"]+)"', form),
            "values": re.findall(r'name="values" value="([^"]+)"', form),
            "base": re.search(r'name="base" value="([^"]+)"', form).group(1),
            "terms": re.search(r'name="terms" value="([^"]*)"', form).group(1)}
    return data


def test_preview_changes_nothing_and_apply_reaches_every_copy(client):
    ws, pid, tid = _study(client)
    h_mail = _hl(client, pid, tid, "email me at jane.doe@example.com")
    h_price = _hl(client, pid, tid, "Pricing was fine for us")  # after the redacted words: its place moves
    h_gone = _hl(client, pid, tid, "Ask Mr Smith about it")
    rid, _ = _report(client, pid, [h_mail])
    a = BODY.index("Pricing was fine")
    with SessionLocal() as db:
        ai = AIResult(project_id=uuid.UUID(pid), kind="answer", question="What did Jane Doe say?", provider="test",
                      model="t", result={"answer": "Jane Doe was fine with pricing.", "citations": [
                          {"transcript_id": tid, "quote": "Pricing was fine for us", "start_offset": a,
                           "end_offset": a + 23}]})
        db.add(ai)
        db.commit()
        ai_id = ai.id
    assert client.delete(f"/api/v1/projects/{pid}/highlights/{h_gone}").status_code == 204

    page = client.get(f"/p/{pid}/t/{tid}")
    assert f"/p/{pid}/t/{tid}/redact" in page.text
    page = client.get(f"/p/{pid}/t/{tid}/redact")
    assert page.status_code == 200
    assert "not anonymization" in page.text and "jane.doe@example.com" in page.text and "[card number]" in page.text
    assert "saved version" in page.text and "recycle bin" in page.text
    with SessionLocal() as db:
        assert db.get(Transcript, uuid.UUID(tid)).body == BODY.strip()  # looking changed nothing

    data = _form(page.text)
    assert "email:jane.doe@example.com" in data["values"]
    r = client.post(f"/p/{pid}/t/{tid}/redact", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert "Redacted" in client.get(r.headers["location"]).text

    with SessionLocal() as db:
        t = db.get(Transcript, uuid.UUID(tid))
        for gone in ("jane.doe@example.com", "415-555-0134", "Baker Street", "4111", "Jane", "Smith"):
            assert gone not in t.body and gone not in t.title and gone not in (t.participant or ""), gone
        assert "2024-03-05" in t.body and "$1,200" in t.body
        assert t.title == "Call with [name 1]" and t.participant == "[name 1]"
        hm = db.get(Highlight, uuid.UUID(h_mail))
        assert hm.text == "email me at [email]" and t.body[hm.start_offset:hm.end_offset] == hm.text
        hp = db.get(Highlight, uuid.UUID(h_price))
        assert t.body[hp.start_offset:hp.end_offset] == "Pricing was fine for us"
        c = db.get(AIResult, ai_id)
        cit = c.result["citations"][0]
        assert t.body[cit["start_offset"]:cit["end_offset"]] == "Pricing was fine for us"
        assert "Jane" not in c.result["answer"] and "Jane" not in c.question
        quotes = db.execute(text("SELECT quote, transcript_title, participant FROM report_quotes q JOIN "
                                 "report_findings f ON f.id = q.finding_id WHERE f.report_id = :r"),
                            {"r": rid}).all() if _has_finding_fk(db) else db.execute(text(
                                "SELECT quote, transcript_title, participant FROM report_quotes WHERE report_id = :r"),
                                {"r": rid}).all()
        assert quotes and all("jane.doe" not in q[0] and "Jane" not in (q[1] or "") for q in quotes)
        # nothing older keeps the words: history, the bin
        for v in db.scalars(select(TranscriptVersion).where(TranscriptVersion.transcript_id == uuid.UUID(tid))):
            snap = str(v.snapshot)
            assert "jane.doe@example.com" not in snap and "4111 1111" not in snap and "Smith" not in snap
        newest = db.scalars(select(TranscriptVersion).where(TranscriptVersion.transcript_id == uuid.UUID(tid))
                            .order_by(TranscriptVersion.saved_at.desc())).first()
        assert newest.note == redaction.VERSION_NOTE
        for row in db.execute(text("SELECT title, detail, snapshot::text FROM bin_items WHERE project_id = :p"),
                              {"p": pid}).all():
            assert "Smith" not in " ".join(str(x) for x in row)
        for snap in db.execute(text("SELECT v.snapshot::text FROM report_versions v WHERE v.report_id = :r"),
                               {"r": rid}).scalars():
            assert "jane.doe@example.com" not in snap
        ev = db.scalar(select(AuditEvent).where(AuditEvent.action == "transcript.redacted",
                                                AuditEvent.workspace_id == uuid.UUID(ws["id"])))
        assert ev is not None and ev.details["kinds"]["email"] == 1
        assert "jane" not in str(ev.details).lower() and "4111" not in str(ev.details)
    # search follows: the old words find nothing, the labels are there
    hits = client.get(f"/api/v1/projects/{pid}/search", params={"q": '"jane.doe@example.com"'}).json()
    assert hits == []
    assert client.get(f"/api/v1/projects/{pid}/search", params={"q": "Smith"}).json() == []
    # the history says what happened
    assert redaction.VERSION_NOTE in client.get(f"/p/{pid}/t/{tid}/history").text


def test_reaches_versions_of_a_report_in_the_bin(client):
    # a binned report keeps its saved versions, which hold the quote: restoring it must not bring the words back
    ws, pid, tid = _study(client)
    h_mail = _hl(client, pid, tid, "email me at jane.doe@example.com")
    rid, _ = _report(client, pid, [h_mail])
    assert client.post(f"/p/{pid}/r/{rid}/delete").status_code in (200, 303)
    with SessionLocal() as db:
        snap = db.scalar(text("SELECT snapshot::text FROM bin_items WHERE item_id = :r"), {"r": rid})
    assert "report_versions" in snap and "jane.doe@example.com" in snap
    data = _form(client.get(f"/p/{pid}/t/{tid}/redact").text)
    assert client.post(f"/p/{pid}/t/{tid}/redact", data=data, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        snap = db.scalar(text("SELECT snapshot::text FROM bin_items WHERE item_id = :r"), {"r": rid})
    assert "jane.doe@example.com" not in snap


def _has_finding_fk(db) -> bool:
    return bool(db.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'report_quotes' "
                                "AND column_name = 'finding_id'")).first())


def test_only_ticked_values_go_and_the_interview_must_not_have_changed(client):
    ws, pid, tid = _study(client)
    data = _form(client.get(f"/p/{pid}/t/{tid}/redact").text)
    keep = [v for v in data["values"] if v != "email:jane.doe@example.com"]
    with SessionLocal() as db:  # someone edits the interview meanwhile
        db.get(Transcript, uuid.UUID(tid)).title = "Call with Jane Doe (edited)"
        db.commit()
    r = client.post(f"/p/{pid}/t/{tid}/redact", data={**data, "values": ["email:jane.doe@example.com"]})
    assert r.status_code == 422 and "changed since you looked" in r.text
    with SessionLocal() as db:
        assert "jane.doe@example.com" in db.get(Transcript, uuid.UUID(tid)).body

    data = _form(client.get(f"/p/{pid}/t/{tid}/redact").text)
    r = client.post(f"/p/{pid}/t/{tid}/redact", data={**data, "values": ["email:jane.doe@example.com"]},
                    follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        t = db.get(Transcript, uuid.UUID(tid))
        assert "[email]" in t.body and "415-555-0134" in t.body and "Jane Doe" in t.body
    assert keep  # the rest stayed because they weren't ticked

    r = client.post(f"/p/{pid}/t/{tid}/redact", data={**_form(client.get(f"/p/{pid}/t/{tid}/redact").text),
                                                      "values": []})
    assert r.status_code == 422 and "Tick at least one" in r.text
    r = client.post(f"/p/{pid}/t/{tid}/redact", data={**_form(client.get(f"/p/{pid}/t/{tid}/redact").text),
                                                      "values": ["email:someone@else.com"]})
    assert r.status_code == 422 and "no longer in the interview" in r.text


def test_own_terms_and_viewers(app, client):
    ws, pid, tid = _study(client)
    page = client.post(f"/p/{pid}/t/{tid}/redact/find", data={"kinds": [], "terms": "Acme Corp\nrollout"})
    assert page.status_code == 200 and "Acme Corp" in page.text and "[redacted]" in page.text
    data = _form(page.text)
    assert set(data["values"]) == {"term:Acme Corp", "term:rollout"}
    assert client.post(f"/p/{pid}/t/{tid}/redact", data=data, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert "[redacted] handled the [redacted]" in db.get(Transcript, uuid.UUID(tid)).body

    viewer = signed_in_client(app)
    add_member(client, ws, viewer.email, "viewer")
    assert viewer.get(f"/p/{pid}/t/{tid}/redact").status_code == 403
    assert viewer.post(f"/p/{pid}/t/{tid}/redact", data=data).status_code == 403
    assert "/redact\"" not in viewer.get(f"/p/{pid}/t/{tid}").text


def test_api_preview_and_apply(client):
    ws, pid, tid = _study(client)
    r = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/redaction/preview", json={"kinds": ["phone"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["key"] for f in body["findings"]] == ["phone:415-555-0134"]
    assert body["findings"][0]["places"][0]["field"] == "body"
    r = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/redaction",
                    json={"kinds": ["phone"], "values": ["phone:415-555-0134"], "fingerprint": "stale"})
    assert r.status_code == 409
    r = client.post(f"/api/v1/projects/{pid}/transcripts/{tid}/redaction",
                    json={"kinds": ["phone"], "values": ["phone:415-555-0134"], "fingerprint": body["fingerprint"]})
    assert r.status_code == 200, r.text
    assert r.json()["redacted"] == 1 and r.json()["places"] == 1
    with SessionLocal() as db:
        assert "call [phone]." in db.get(Transcript, uuid.UUID(tid)).body


def test_owners_can_delete_stored_exports_with_the_old_words(app, client):
    from app.models import ScheduledExport
    ws, pid, tid = _study(client)
    with SessionLocal() as db:
        ex = ScheduledExport(workspace_id=uuid.UUID(ws["id"]), filename="x.zip", data=b"zip", size_bytes=3,
                             sha256="0", transcripts=1, transcript_ids=[uuid.UUID(tid)])
        db.add(ex)
        db.commit()
        ex_id = ex.id
    editor = signed_in_client(app)
    add_member(client, ws, editor.email, "editor")
    page = editor.get(f"/p/{pid}/t/{tid}/redact").text
    assert "An owner can delete it" in page and 'name="delete_exports"' not in page
    r = editor.post(f"/p/{pid}/t/{tid}/redact", data={**_form(page), "delete_exports": "on"})
    assert r.status_code == 422 and "Only owners" in r.text
    page = client.get(f"/p/{pid}/t/{tid}/redact").text
    assert 'name="delete_exports"' in page
    r = client.post(f"/p/{pid}/t/{tid}/redact", data={**_form(page), "delete_exports": "on"}, follow_redirects=False)
    assert r.status_code == 303 and "export+deleted" in r.headers["location"].replace("%20", "+")
    with SessionLocal() as db:
        assert db.get(ScheduledExport, ex_id) is None


# --- workspace rules -----------------------------------------------------------------------------------------------------

def test_workspace_rules_owner_sets_members_read(app, client):
    ws, pid, tid = _study(client)
    r = client.post(f"/w/{ws['slug']}/redaction", data={"kinds": ["email", "phone"], "terms": "Acme Corp",
                                                        "remind": "on"}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        rules = db.get(RedactionRules, uuid.UUID(ws["id"]))
        assert rules.terms == ["Acme Corp"] and rules.kinds == ["email", "phone"] and rules.remind
    page = client.get(f"/p/{pid}/t/{tid}/redact").text
    assert "term:Acme Corp" in page and "email:jane.doe@example.com" in page and "value=\"address:" not in page
    assert "may be personal" in client.get(f"/p/{pid}/t/{tid}").text

    editor = signed_in_client(app)
    add_member(client, ws, editor.email, "editor")
    assert "Acme Corp" in editor.get(f"/w/{ws['slug']}/redaction").text
    assert editor.post(f"/w/{ws['slug']}/redaction", data={"terms": ""}).status_code == 403
    r = client.post(f"/w/{ws['slug']}/redaction", data={"terms": "x"})
    assert r.status_code == 422 and "two characters" in r.text


def test_rules_table_is_listed_for_export():
    from app import export
    assert "redaction_rules" in export.NOT_EXPORTED


# --- plans -----------------------------------------------------------------------------------------------------------

from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: E402,F401
from tests.test_plan_features import end_plan  # noqa: E402


def _ws_study(client, ws):
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Plan study"}).json()["id"]
    tid = client.post(f"/api/v1/projects/{pid}/transcripts",
                      json={"title": "Call", "participant": "Jane Doe", "body": BODY}).json()["id"]
    return pid, tid


def test_starter_finds_details_but_not_own_terms_or_rules(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid, tid = _ws_study(client, ws)
    page = client.get(f"/p/{pid}/t/{tid}/redact")
    assert page.status_code == 200 and "jane.doe@example.com" in page.text and "Team plan" in page.text
    r = client.post(f"/p/{pid}/t/{tid}/redact/find", data={"kinds": ["email"], "terms": "Acme Corp"})
    assert r.status_code == 422
    with SessionLocal() as db:  # rules saved while on a bigger plan still apply
        db.add(RedactionRules(workspace_id=uuid.UUID(ws["id"]), terms=["Acme Corp"], kinds=["email"]))
        db.commit()
    assert "Acme Corp" in client.get(f"/p/{pid}/t/{tid}/redact").text
    r = client.post(f"/w/{ws['slug']}/redaction", data={"terms": "Other"}, follow_redirects=False)
    assert r.status_code in (303, 402, 403)
    with SessionLocal() as db:
        assert db.get(RedactionRules, uuid.UUID(ws["id"])).terms == ["Acme Corp"]
    data = _form(client.get(f"/p/{pid}/t/{tid}/redact").text)
    assert client.post(f"/p/{pid}/t/{tid}/redact", data=data, follow_redirects=False).status_code == 303
    end_plan(client, ws["id"], sid, "starter")


def test_team_has_own_terms_business_has_rules(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    pid, tid = _ws_study(client, ws)
    r = client.post(f"/p/{pid}/t/{tid}/redact/find", data={"kinds": [], "terms": "Acme Corp"})
    assert r.status_code == 200 and "term:Acme Corp" in r.text
    r = client.post(f"/w/{ws['slug']}/redaction", data={"terms": "Acme Corp"}, follow_redirects=False)
    assert r.status_code in (303, 402, 403)
    with SessionLocal() as db:
        assert db.get(RedactionRules, uuid.UUID(ws["id"])) is None
    end_plan(client, ws["id"], sid, "team")

    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="business")
    r = client.post(f"/w/{ws['slug']}/redaction", data={"terms": "Acme Corp"}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(RedactionRules, uuid.UUID(ws["id"])).terms == ["Acme Corp"]
    end_plan(client, ws["id"], sid, "business")

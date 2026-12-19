"""The recycle bin (app/recycle_bin.py, app/bin_web.py, the /bin API): deleted projects, interviews, highlights,
tags, reports and decision notes come back whole, with what pointed at them, until BIN_DAYS runs out."""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app import recycle_bin
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, BinItem, DecisionEvidence, DecisionLink, ReportQuote, ReportVersion
from tests.helpers import make_project, signed_in_client
from tests.test_auth import add_member

BODY = "Setup took three weeks because nobody owned the import. Pricing was fine for us."


def _hl(client, pid, tid, phrase, tags=()):
    s = BODY.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights", json={"transcript_id": tid, "start_offset": s,
                                                               "end_offset": s + len(phrase), "tag_ids": list(tags)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _report(client, pid, hids, title="Readout"):
    r = client.post(f"/p/{pid}/reports", data={"title": title}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    r = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": "Imports stall", "body": "No owner."},
                    follow_redirects=False)
    fid = r.headers["location"].split("#f-")[1]
    client.post(f"/p/{pid}/r/{rid}/quotes", data={"h": hids, "to": fid, "stance": "supports"})
    return rid, fid


def _decision(client, pid, hids, rid=None):
    r = client.post(f"/p/{pid}/decisions", data={"title": "Give imports an owner"}, follow_redirects=False)
    did = re.search(r"/d/([0-9a-f-]{36})", r.headers["location"]).group(1)
    client.post(f"/p/{pid}/d/{did}/evidence", data={"h": hids, "stance": "supports"})
    if rid:
        client.post(f"/p/{pid}/d/{did}/links", data={"to": f"r:{rid}"})
    return did


@pytest.fixture
def study(client):
    ws, proj = make_project(client, "Bin study")
    pid = proj["id"]
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": f"Import {uuid.uuid4().hex[:6]}"}).json()
    tid = client.post(f"/api/v1/projects/{pid}/transcripts",
                      json={"title": "Mina, first call", "participant": "Mina Park", "body": BODY}).json()["id"]
    h1 = _hl(client, pid, tid, "Setup took three weeks", [tag["id"]])
    h2 = _hl(client, pid, tid, "Pricing was fine for us")
    return {"ws": ws, "pid": pid, "tid": tid, "tag": tag, "h1": h1, "h2": h2}


def _bin(client, ws_id):
    r = client.get(f"/api/v1/workspaces/{ws_id}/bin")
    assert r.status_code == 200, r.text
    return r.json()


def _entry(client, ws_id, item_id):
    return next(e for e in _bin(client, ws_id) if e["item_id"] == item_id)


def _highlights(client, pid):
    return {h["id"]: h for h in client.get(f"/api/v1/projects/{pid}/highlights").json()}


def test_interview_comes_back_with_highlights_tags_and_the_quotes_that_used_them(client, study):
    pid, ws = study["pid"], study["ws"]
    rid, _ = _report(client, pid, [study["h1"], study["h2"]])
    did = _decision(client, pid, [study["h1"]])

    assert client.delete(f"/api/v1/projects/{pid}/transcripts/{study['tid']}").status_code == 204
    assert _highlights(client, pid) == {}
    with SessionLocal() as db:  # the report and the note keep their copies, unlinked
        assert db.scalars(select(ReportQuote.highlight_id).where(ReportQuote.report_id == rid)).all() == [None, None]
        assert db.scalars(select(DecisionEvidence.highlight_id).where(
            DecisionEvidence.decision_id == did)).all() == [None]
    e = _entry(client, ws["id"], study["tid"])
    assert e["kind"] == "transcript" and e["title"] == "Mina, first call" and "2 highlights" in e["detail"]

    r = client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore")
    assert r.status_code == 200, r.text and r.json() == {"kind": "transcript", "item_id": study["tid"]}
    hs = _highlights(client, pid)
    assert set(hs) == {study["h1"], study["h2"]}
    assert [t["id"] for t in hs[study["h1"]]["tags"]] == [study["tag"]["id"]]
    with SessionLocal() as db:
        assert sorted(map(str, db.scalars(select(ReportQuote.highlight_id).where(ReportQuote.report_id == rid)))) \
            == sorted([study["h1"], study["h2"]])
        assert [str(x) for x in db.scalars(select(DecisionEvidence.highlight_id).where(
            DecisionEvidence.decision_id == did))] == [study["h1"]]
        assert db.scalar(select(BinItem).where(BinItem.item_id == uuid.UUID(study["tid"]))) is None
        ev = db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]),
                                                 AuditEvent.action == "bin.restored")).all()
        assert ev and ev[-1].target == "Mina, first call"
    assert "Setup took three weeks" in client.get(f"/p/{pid}/t/{study['tid']}").text


def test_tag_comes_back_on_its_highlights(client, study):
    ws, tag = study["ws"], study["tag"]
    assert client.delete(f"/api/v1/workspaces/{ws['id']}/tags/{tag['id']}").status_code == 204
    assert _highlights(client, study["pid"])[study["h1"]]["tags"] == []
    e = _entry(client, ws["id"], tag["id"])
    assert e["kind"] == "tag" and e["project_id"] is None
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    assert [t["name"] for t in _highlights(client, study["pid"])[study["h1"]]["tags"]] == [tag["name"]]


def test_tag_with_a_name_now_taken_says_what_to_do(client, study):
    ws, tag = study["ws"], study["tag"]
    client.delete(f"/api/v1/workspaces/{ws['id']}/tags/{tag['id']}")
    assert client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": tag["name"]}).status_code == 201
    e = _entry(client, ws["id"], tag["id"])
    r = client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore")
    assert r.status_code == 409 and "already a tag called" in r.json()["detail"]
    assert _entry(client, ws["id"], tag["id"])  # still in the bin, nothing half-restored


def test_highlight_waits_for_its_interview(client, study):
    pid, ws = study["pid"], study["ws"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h2']}")
    client.delete(f"/api/v1/projects/{pid}/transcripts/{study['tid']}")
    h = _entry(client, ws["id"], study["h2"])
    r = client.post(f"/api/v1/workspaces/{ws['id']}/bin/{h['id']}/restore")
    assert r.status_code == 409
    assert "“Mina, first call” is in the recycle bin too. Restore that first." in r.json()["detail"]
    t = _entry(client, ws["id"], study["tid"])
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{t['id']}/restore").status_code == 200
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{h['id']}/restore").status_code == 200
    assert set(_highlights(client, pid)) == {study["h1"], study["h2"]}


def test_report_and_decision_note_come_back_from_the_web_bin(client, study):
    pid, ws = study["pid"], study["ws"]
    rid, fid = _report(client, pid, [study["h1"]])
    did = _decision(client, pid, [study["h2"]], rid=rid)
    r = client.post(f"/p/{pid}/r/{rid}/delete", follow_redirects=True)
    assert "You can restore it from the recycle bin for 30 days." in r.text
    with SessionLocal() as db:
        assert db.scalars(select(DecisionLink.report_id).where(DecisionLink.decision_id == did)).all() == [None]
    client.post(f"/p/{pid}/d/{did}/delete")

    page = client.get(f"/w/{ws['slug']}/bin")
    assert page.status_code == 200
    assert "Readout" in page.text and "Give imports an owner" in page.text and "Bin study" in page.text
    rb = _entry(client, ws["id"], rid)
    r = client.post(f"/w/{ws['slug']}/bin/{rb['id']}/restore", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/p/{pid}/r/{rid}")
    report = client.get(f"/p/{pid}/r/{rid}").text
    assert "Imports stall" in report and "Setup took three weeks" in report
    db_ = _entry(client, ws["id"], did)
    client.post(f"/w/{ws['slug']}/bin/{db_['id']}/restore")
    with SessionLocal() as db:  # the note's link to the report is back too
        assert [str(x) for x in db.scalars(select(DecisionLink.report_id).where(DecisionLink.decision_id == did))] \
            == [rid]
        assert db.scalar(select(ReportVersion).where(ReportVersion.report_id == rid)) is not None


def test_project_comes_back_whole(client, study):
    pid, ws = study["pid"], study["ws"]
    rid, _ = _report(client, pid, [study["h1"]])
    name = client.get(f"/api/v1/projects/{pid}").json()["name"]
    r = client.post(f"/p/{pid}/delete", data={"confirm": name}, follow_redirects=True)
    assert "recycle bin" in r.text
    assert client.get(f"/api/v1/projects/{pid}").status_code == 404
    e = _entry(client, ws["id"], pid)
    assert e["kind"] == "project" and "1 interview" in e["detail"]
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    assert set(_highlights(client, pid)) == {study["h1"], study["h2"]}
    assert "Imports stall" in client.get(f"/p/{pid}/r/{rid}").text


def test_who_sees_the_bin(app, client, study):
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h2']}")
    viewer, editor = signed_in_client(app), signed_in_client(app)
    add_member(client, ws, viewer.email, "viewer")
    add_member(client, ws, editor.email, "editor")
    assert viewer.get(f"/api/v1/workspaces/{ws['id']}/bin").status_code == 403
    assert viewer.get(f"/w/{ws['slug']}/bin").status_code == 403
    assert "Recycle bin" not in viewer.get(f"/w/{ws['slug']}/tools").text
    assert [e["item_id"] for e in _bin(editor, ws["id"])] == [study["h2"]]
    assert "Recycle bin" in editor.get(f"/w/{ws['slug']}/tools").text
    # only owners empty it
    assert editor.post(f"/w/{ws['slug']}/bin/empty", follow_redirects=False).status_code == 403
    # items from a private project are only for the people on it
    client.post(f"/p/{pid}/private")
    assert _bin(editor, ws["id"]) == []
    e = _entry(client, ws["id"], study["h2"])
    assert editor.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 404


def test_private_project_in_the_bin_stays_private(app, client, study):
    ws, pid = study["ws"], study["pid"]
    editor = signed_in_client(app)
    add_member(client, ws, editor.email, "editor")
    client.post(f"/p/{pid}/private")
    name = client.get(f"/api/v1/projects/{pid}").json()["name"]
    client.post(f"/p/{pid}/delete", data={"confirm": name})
    assert _bin(editor, ws["id"]) == []
    assert [e["kind"] for e in _bin(client, ws["id"])] == ["project"]


def test_delete_for_good_and_empty(client, study):
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h2']}")
    e = _entry(client, ws["id"], study["h1"])
    assert client.delete(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}").status_code == 204
    assert [x["item_id"] for x in _bin(client, ws["id"])] == [study["h2"]]
    r = client.post(f"/w/{ws['slug']}/bin/empty", follow_redirects=True)
    assert r.status_code == 200 and "Nothing here." in r.text
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))))
    assert {"bin.deleted_forever", "bin.emptied"} <= actions


def test_expired_items_are_deleted_for_good(client, study):
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    with SessionLocal() as db:
        db.execute(text("UPDATE bin_items SET purge_after = now() - interval '1 minute' WHERE item_id = :i"),
                   {"i": study["h1"]})
        db.commit()
        assert recycle_bin.purge_expired(db) >= 1
        db.commit()
        assert db.scalar(select(BinItem).where(BinItem.item_id == uuid.UUID(study["h1"]))) is None
        assert db.scalar(select(AuditEvent).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]),
                                                  AuditEvent.action == "bin.expired")) is not None


def test_days_left_is_shown(client, study):
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    with SessionLocal() as db:
        db.execute(text("UPDATE bin_items SET purge_after = now() + interval '36 hours' WHERE item_id = :i"),
                   {"i": study["h1"]})
        db.commit()
    assert "2 more days" in client.get(f"/w/{ws['slug']}/bin").text


def test_no_bin_when_bin_days_is_zero(client, study, monkeypatch):
    monkeypatch.setattr(get_settings(), "bin_days", 0)
    pid, ws = study["pid"], study["ws"]
    r = client.post(f"/p/{pid}/h/{study['h1']}/delete", follow_redirects=True)
    assert "You can restore it" not in r.text
    assert study["h1"] not in _highlights(client, pid)
    assert _bin(client, ws["id"]) == []
    page = client.get(f"/p/{pid}/t/{study['tid']}").text
    assert "This cannot be undone." in page


def test_deleting_the_workspace_empties_its_bin(client, study):
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    assert client.delete(f"/api/v1/workspaces/{ws['id']}", params={"confirm": ws["slug"]}).status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(BinItem).where(BinItem.workspace_id == uuid.UUID(ws["id"]))) is None


def test_bin_is_not_in_the_export(client, study):
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h2']}")
    r = client.get(f"/api/v1/workspaces/{ws['id']}/export")
    assert r.status_code == 200
    assert "Pricing was fine for us" not in r.content.decode("utf-8", "ignore")


def test_read_only_plan_can_restore_and_delete_for_good(client, monkeypatch, study):
    """The bin keeps deleting what's past its days whatever the plan, so restoring can't wait for a new plan."""
    from app import billing
    ws, pid = study["ws"], study["pid"]
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    e = _entry(client, ws["id"], study["h1"])

    def locked(db, w, st=None):
        if str(w.id) == ws["id"]:
            raise billing.PlanLocked(w, "This workspace is read-only.")
    monkeypatch.setattr(billing, "check_writable", locked)
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    assert study["h1"] in _highlights(client, pid)
    assert client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}").status_code == 402  # still read-only
    monkeypatch.undo()
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    e = _entry(client, ws["id"], study["h1"])
    monkeypatch.setattr(billing, "check_writable", locked)
    assert client.delete(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}").status_code == 204


def test_bin_link_on_all_tools_and_delete_wording(client, study):
    ws, pid = study["ws"], study["pid"]
    assert f'href="/w/{ws["slug"]}/bin"' in client.get(f"/w/{ws['slug']}/tools").text
    page = client.get(f"/p/{pid}/t/{study['tid']}").text
    assert "It stays in the recycle bin for 30 days." in page


def test_recycle_bin_days_setting_default():
    assert get_settings().bin_days == 30 and recycle_bin.enabled()


def test_snapshot_covers_new_tables_on_its_own():
    """capture() reads the foreign keys from the database, so a table added later (comments, say) that hangs off a
    highlight with ON DELETE CASCADE is kept and put back without changing the bin."""
    sc = recycle_bin.schema()
    kids = {fk.child for fk in sc.children("highlights")}
    assert "highlight_tags" in kids
    assert "transcription_jobs" not in {fk.child for fk in sc.children("projects")}


def test_background_clean_up_runs_and_stops(monkeypatch):
    calls = []
    monkeypatch.setattr(recycle_bin, "purge_expired", lambda db: calls.append(1) or 0)
    recycle_bin.stop_background()
    assert recycle_bin.start_background(interval=0.05, first_delay=0)
    import time
    for _ in range(100):
        if calls:
            break
        time.sleep(0.02)
    recycle_bin.stop_background()
    assert calls


def test_deleted_at_is_recent(client, study):
    client.delete(f"/api/v1/projects/{study['pid']}/highlights/{study['h1']}")
    e = _entry(client, study["ws"]["id"], study["h1"])
    deleted = datetime.fromisoformat(e["deleted_at"])
    purge = datetime.fromisoformat(e["purge_after"])
    assert abs((purge - deleted) - timedelta(days=30)) < timedelta(seconds=5)
    assert datetime.now(timezone.utc) - deleted < timedelta(minutes=5)


def test_comments_come_back_with_their_highlight(client, study):
    pid, ws = study["pid"], study["ws"]
    r = client.post(f"/p/{pid}/comments", data={"on": f"highlight:{study['h1']}", "body": "Worth a follow-up"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    with SessionLocal() as db:
        top = db.execute(text("SELECT id FROM comments WHERE highlight_id = :h"), {"h": study["h1"]}).scalar()
    r = client.post(f"/p/{pid}/comments", data={"on": f"highlight:{study['h1']}", "body": "Agreed",
                                                "reply_to": str(top)}, follow_redirects=False)
    assert r.status_code == 303, r.text
    client.delete(f"/api/v1/projects/{pid}/highlights/{study['h1']}")
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM comments WHERE highlight_id = :h"), {"h": study["h1"]}).scalar() == 0
    e = _entry(client, ws["id"], study["h1"])
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    with SessionLocal() as db:
        assert db.execute(text("SELECT body FROM comments WHERE highlight_id = :h ORDER BY created_at"),
                          {"h": study["h1"]}).scalars().all() == ["Worth a follow-up", "Agreed"]


def test_restored_highlight_follows_its_words_after_the_interview_changed(client, study):
    pid, ws = study["pid"], study["ws"]
    for h in ("h1", "h2"):
        client.delete(f"/api/v1/projects/{pid}/highlights/{study[h]}")
    new_body = "Some words first. Pricing was fine for us. Setup was quick in the end."
    with SessionLocal() as db:
        db.execute(text("UPDATE transcripts SET body = :b WHERE id = :t"), {"b": new_body, "t": study["tid"]})
        db.commit()
    for h in ("h1", "h2"):
        e = _entry(client, ws["id"], study[h])
        assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    got = _highlights(client, pid)
    moved, gone = got[study["h2"]], got[study["h1"]]
    assert new_body[moved["start_offset"]:moved["end_offset"]] == "Pricing was fine for us"
    # its words are no longer there: the quote stays, the place goes
    assert gone["start_offset"] is None and gone["text"] == "Setup took three weeks"


def test_undo_after_a_delete_puts_it_back_on_the_same_page(client, study):
    """The notice after a delete has an Undo button (a signed link to the bin entry); it restores the highlight and
    comes back to the page it was pressed on, so the card reappears where it was."""
    pid, tid = study["pid"], study["tid"]
    page = f"/p/{pid}/t/{tid}"
    r = client.post(f"/p/{pid}/h/{study['h2']}/delete", follow_redirects=False)
    assert "&undo=" in r.headers["location"]
    html = client.get(r.headers["location"]).text
    action = re.search(r'<form id="undo-form" method="post" action="([^"]+)"', html).group(1).replace("&amp;", "&")
    assert 'form="undo-form">Undo</button>' in html and action.startswith(f"/w/{study['ws']['slug']}/bin/")
    back = client.post(action, follow_redirects=False)
    assert back.headers["location"].split("?")[0] == page
    assert f'id="h-{study["h2"]}"' in client.get(page).text
    # an undo link someone else made (wrong signature) shows no button
    forged = r.headers["location"].replace("&us=", "&us=0")
    assert "undo-form" not in client.get(forged).text


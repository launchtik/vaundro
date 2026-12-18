"""Version history for reports and decision notes (app/versions.py, app/history_web.py): every saved state, who
saved it, and a way back. Seeing and restoring versions is the "version_history" plan feature (Team and up)."""
import re
import uuid

import pytest
from sqlalchemy import select, text

from app import versions
from app.db import SessionLocal
from app.models import AuditEvent, Decision, DecisionVersion, Report, ReportFinding, ReportVersion
from tests.helpers import make_project, signed_in_client
from tests.test_auth import add_member
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan

BODY = "Setup took three weeks because nobody owned the import. Pricing was fine for us."


@pytest.fixture
def study(client):
    ws, proj = make_project(client, "History study")
    pid = proj["id"]
    tid = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Mina", "body": BODY}).json()["id"]
    s = BODY.index("Setup took three weeks")
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": tid, "start_offset": s, "end_offset": s + 22}).json()["id"]
    return {"ws": ws, "pid": pid, "h": h}


def _report(client, pid, title="Readout"):
    r = client.post(f"/p/{pid}/reports", data={"title": title}, follow_redirects=False)
    return re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)


def _edit(client, pid, rid, **fields):
    data = {"title": "Readout", "summary": "", "objectives": "", "limitations": "", "recommendations": ""} | fields
    r = client.post(f"/p/{pid}/r/{rid}/edit", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text


def _versions(model, fk, item_id):
    with SessionLocal() as db:
        return list(db.scalars(select(model).where(getattr(model, fk) == uuid.UUID(item_id))
                               .order_by(model.saved_at, model.created_at)))


def _age(table, item_fk, item_id, minutes=11):
    """Make the versions so far look older, as if the next edit came in a later sitting."""
    with SessionLocal() as db:
        db.execute(text(f"UPDATE {table} SET saved_at = saved_at - make_interval(mins => :m), "
                        f"created_at = created_at - make_interval(mins => :m) WHERE {item_fk} = :id"),
                   {"m": minutes, "id": item_id})
        db.commit()


def test_one_sitting_is_one_version_and_later_edits_add_more(client, study):
    pid = study["pid"]
    rid = _report(client, pid)
    _edit(client, pid, rid, summary="Import is where teams stall.")
    _edit(client, pid, rid, summary="Import is where new teams stall.")
    vs = _versions(ReportVersion, "report_id", rid)
    assert len(vs) == 1 and vs[0].snapshot["item"]["summary"] == "Import is where new teams stall."
    assert vs[0].saved_by is not None
    _age("report_versions", "report_id", rid)
    _edit(client, pid, rid, summary="Imports stall without an owner.")
    vs = _versions(ReportVersion, "report_id", rid)
    assert [v.snapshot["item"]["summary"] for v in vs] == ["Import is where new teams stall.",
                                                           "Imports stall without an owner."]
    # saving with nothing changed adds nothing
    _age("report_versions", "report_id", rid)
    _edit(client, pid, rid, summary="Imports stall without an owner.")
    assert len(_versions(ReportVersion, "report_id", rid)) == 2


def test_history_page_and_restore_bring_back_text_and_findings(client, study):
    pid = study["pid"]
    rid = _report(client, pid)
    _edit(client, pid, rid, summary="First answer.")
    r = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": "Imports stall", "body": "No owner."},
                    follow_redirects=False)
    fid = r.headers["location"].split("#f-")[1]
    client.post(f"/p/{pid}/r/{rid}/quotes", data={"h": [study["h"]], "to": fid, "stance": "supports"})
    _age("report_versions", "report_id", rid)
    old = _versions(ReportVersion, "report_id", rid)[-1]
    # a later sitting rewrites the summary and removes the finding (and its quote with it)
    _edit(client, pid, rid, summary="Second answer.")
    client.post(f"/p/{pid}/r/{rid}/findings/{fid}/delete")

    page = client.get(f"/p/{pid}/r/{rid}/history")
    assert page.status_code == 200
    assert "Summary changed" in page.text and "1 finding removed" in page.text and "Current" in page.text
    view = client.get(f"/p/{pid}/r/{rid}/history/{old.id}")
    assert view.status_code == 200 and "First answer." in view.text and "Imports stall" in view.text
    assert "Setup took three weeks" in view.text and "Restore this version" in view.text

    r = client.post(f"/p/{pid}/r/{rid}/history/{old.id}/restore", follow_redirects=True)
    assert r.status_code == 200 and "Restored the version saved" in r.text
    assert "First answer." in r.text and "Imports stall" in r.text and "Setup took three weeks" in r.text
    with SessionLocal() as db:
        rep = db.get(Report, uuid.UUID(rid))
        assert rep.summary == "First answer."
        assert db.get(ReportFinding, uuid.UUID(fid)) is not None  # same id, so links to it still work
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "report.version_restored",
                                                  AuditEvent.target == "Readout")) is not None
    vs = _versions(ReportVersion, "report_id", rid)
    assert vs[-1].note.startswith("Restored the version saved")
    assert any(v.snapshot["item"]["summary"] == "Second answer." for v in vs)  # the restore can be undone
    assert "Restored the version saved" in client.get(f"/p/{pid}/r/{rid}/history").text


def test_decision_restore_keeps_status_and_brings_back_evidence(client, study):
    pid = study["pid"]
    r = client.post(f"/p/{pid}/decisions", data={"title": "Give imports an owner"}, follow_redirects=False)
    did = re.search(r"/d/([0-9a-f-]{36})", r.headers["location"]).group(1)
    form = {"title": "Give imports an owner", "question": "", "outcome": "Every import gets an owner.",
            "rationale": "", "decided_on": "2026-12-01", "decided_by": "Product team"}
    client.post(f"/p/{pid}/d/{did}/edit", data=form)
    client.post(f"/p/{pid}/d/{did}/evidence", data={"h": [study["h"]], "stance": "supports"})
    _age("decision_versions", "decision_id", did)
    old = _versions(DecisionVersion, "decision_id", did)[-1]
    client.post(f"/p/{pid}/d/{did}/edit", data=form | {"outcome": "Imports stay as they are.", "decided_on": ""})
    with SessionLocal() as db:
        ev_id = db.execute(text("SELECT id FROM decision_evidence WHERE decision_id = :d"), {"d": did}).scalar()
    client.post(f"/p/{pid}/d/{did}/evidence/{ev_id}/remove")
    client.post(f"/p/{pid}/d/{did}/status", data={"status": "decided"})

    page = client.get(f"/p/{pid}/d/{did}")
    assert f"/p/{pid}/d/{did}/history" in page.text
    hist = client.get(f"/p/{pid}/d/{did}/history").text
    assert "Status and owner changes are in the note" in hist
    client.post(f"/p/{pid}/d/{did}/history/{old.id}/restore")
    with SessionLocal() as db:
        d = db.get(Decision, uuid.UUID(did))
        assert d.outcome == "Every import gets an owner." and str(d.decided_on) == "2026-12-01"
        assert d.status == "decided"  # not part of a version
        assert db.execute(text("SELECT count(*) FROM decision_evidence WHERE decision_id = :d"),
                          {"d": did}).scalar() == 1


def test_viewers_read_history_but_only_editors_restore(app, client, study):
    pid, ws = study["pid"], study["ws"]
    rid = _report(client, pid)
    _edit(client, pid, rid, summary="Hello.")
    v = _versions(ReportVersion, "report_id", rid)[0]
    viewer = signed_in_client(app)
    add_member(client, ws, viewer.email, "viewer")
    page = viewer.get(f"/p/{pid}/r/{rid}/history")
    assert page.status_code == 200 and "Restore" not in page.text.split("<main", 1)[-1]
    assert viewer.post(f"/p/{pid}/r/{rid}/history/{v.id}/restore", follow_redirects=False).status_code == 403
    stranger = signed_in_client(app)
    assert stranger.get(f"/p/{pid}/r/{rid}/history").status_code == 404


def test_versions_of_another_item_are_not_found(client, study):
    pid = study["pid"]
    a, b = _report(client, pid, "A"), _report(client, pid, "B")
    va = _versions(ReportVersion, "report_id", a)[0]
    assert client.get(f"/p/{pid}/r/{b}/history/{va.id}").status_code == 404
    assert client.post(f"/p/{pid}/r/{b}/history/{va.id}/restore").status_code == 404
    assert client.get(f"/p/{pid}/x/{b}/history").status_code == 404


def test_versions_go_to_the_bin_with_their_report(client, study):
    pid, ws = study["pid"], study["ws"]
    rid = _report(client, pid)
    _edit(client, pid, rid, summary="Kept.")
    n = len(_versions(ReportVersion, "report_id", rid))
    client.post(f"/p/{pid}/r/{rid}/delete")
    assert _versions(ReportVersion, "report_id", rid) == []
    entry = next(e for e in client.get(f"/api/v1/workspaces/{ws['id']}/bin").json() if e["item_id"] == rid)
    client.post(f"/api/v1/workspaces/{ws['id']}/bin/{entry['id']}/restore")
    assert len(_versions(ReportVersion, "report_id", rid)) == n


def test_old_versions_are_trimmed(client, study, monkeypatch):
    monkeypatch.setattr(versions, "MAX_VERSIONS", 3)
    rid = _report(client, study["pid"])
    with SessionLocal() as db:
        for i in range(5):
            db.execute(text("UPDATE reports SET summary = :s WHERE id = :id"), {"s": f"v{i}", "id": rid})
            versions.record(db, "report", uuid.UUID(rid), None, note=f"step {i}")
        db.commit()
    assert [v.note for v in _versions(ReportVersion, "report_id", rid)] == ["step 2", "step 3", "step 4"]


def test_starter_plan_keeps_versions_but_shows_the_plan(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Starter study"}).json()["id"]
    rid = _report(client, pid)
    _edit(client, pid, rid, summary="Saved anyway.")
    v = _versions(ReportVersion, "report_id", rid)[0]
    page = client.get(f"/p/{pid}/r/{rid}/history")
    assert page.status_code == 200 and "Version history is on the Team plan" in page.text
    assert "Saved anyway." not in page.text
    assert client.get(f"/p/{pid}/r/{rid}/history/{v.id}").status_code == 402
    r = client.post(f"/p/{pid}/r/{rid}/history/{v.id}/restore", follow_redirects=False)
    assert r.status_code == 303 and "Not" in r.headers["location"]
    assert "Team plan" in client.get(f"/p/{pid}/r/{rid}").text
    end_plan(client, ws["id"], sid, "starter")


def test_team_plan_has_history(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="team")
    pid = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Team study"}).json()["id"]
    rid = _report(client, pid)
    _edit(client, pid, rid, summary="Visible.")
    assert "Visible." not in client.get(f"/p/{pid}/r/{rid}/history").text  # the list shows what changed
    v = _versions(ReportVersion, "report_id", rid)[0]
    assert "Visible." in client.get(f"/p/{pid}/r/{rid}/history/{v.id}").text
    end_plan(client, ws["id"], sid, "team")

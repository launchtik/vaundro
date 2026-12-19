"""Editing a report together, report templates, and sharing a report outside the workspace.

app/reports.py (save/edit_finding with base fingerprints), app/report_templates.py, app/report_shares.py,
app/share_web.py. Hosted plan gating: "report_templates" and "report_sharing" are Team and Business.
"""
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import mail, report_shares, reports
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, Report, ReportShare, ReportShareView, ReportTemplate, Workspace
from tests.helpers import make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan
from tests.test_private_projects import join

BODY = "Mina said the import took three weeks. Nobody owned it. Ben said it took an afternoon."


def _report(client, pid, title="Onboarding readout", template=""):
    r = client.post(f"/p/{pid}/reports", data={"title": title, "template": template}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)


def _bases(html: str, scope: str = "") -> dict:
    """The base_* fingerprints of the first form whose action ends in ``scope``/edit."""
    i = html.index(f'{scope}/edit"') if scope else html.index('/edit" class="stack">')
    form = html[i:html.index("</form>", i)]
    return dict(re.findall(r'name="(base_[a-z]+)" value="([0-9a-f]+)"', form))


def _anon(app):
    return TestClient(app, headers={"origin": "http://testserver"})


@pytest.fixture
def study(client):
    ws, proj = make_project(client, "Collab study")
    pid = proj["id"]
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": "Mina Park, first call", "participant": "Mina Park", "body": BODY}).json()
    s = BODY.index("the import took three weeks")
    hid = client.post(f"/api/v1/projects/{pid}/highlights",
                      json={"transcript_id": t["id"], "start_offset": s, "end_offset": s + 27}).json()["id"]
    rid = _report(client, pid)
    client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Onboarding readout", "summary": "Import is slow.",
                                                 "objectives": "Learn why."})
    fid = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": "Nobody owns the import"},
                      follow_redirects=False).headers["location"].split("#f-")[1]
    client.post(f"/p/{pid}/r/{rid}/quotes", data={"h": [hid], "to": fid, "stance": "supports"})
    return {"ws": ws, "pid": pid, "rid": rid, "fid": fid}


# --- editing together -----------------------------------------------------------------------------------

def test_two_editors_on_different_sections_both_keep_their_work(client, study):
    pid, rid = study["pid"], study["rid"]
    page = client.get(f"/p/{pid}/r/{rid}").text
    base = _bases(page)
    assert set(base) >= {"base_title", "base_summary", "base_objectives"}
    # A saves the summary; B, with the same old form, saves the objectives
    a = {"title": "Onboarding readout", "summary": "Import is slow for new teams.", "objectives": "Learn why.",
         **base}
    assert client.post(f"/p/{pid}/r/{rid}/edit", data=a, follow_redirects=False).status_code == 303
    b = {"title": "Onboarding readout", "summary": "Import is slow.", "objectives": "Learn why setup stalls.",
         **base}
    assert client.post(f"/p/{pid}/r/{rid}/edit", data=b, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        r = db.get(Report, rid)
        assert r.summary == "Import is slow for new teams." and r.objectives == "Learn why setup stalls."
    page = client.get(f"/p/{pid}/r/{rid}").text
    assert "Changed by Owner" in page


def test_same_section_conflict_keeps_theirs_and_shows_both(client, study, new_client):
    pid, rid = study["pid"], study["rid"]
    ed = new_client()
    join(study["ws"]["id"], ed.email, "editor")
    base = _bases(client.get(f"/p/{pid}/r/{rid}").text)
    first = {"title": "Onboarding readout", "summary": "Owner summary.", "objectives": "Learn why.", **base}
    assert client.post(f"/p/{pid}/r/{rid}/edit", data=first, follow_redirects=False).status_code == 303
    second = {"title": "Onboarding readout", "summary": "Editor summary.", "objectives": "Learn why.", **base}
    r = ed.post(f"/p/{pid}/r/{rid}/edit", data=second)
    assert r.status_code == 409
    assert "Someone else saved while you were editing" in r.text
    assert "Owner summary." in r.text and "Editor summary." in r.text and "Saved by Owner" in r.text
    with SessionLocal() as db:
        assert db.get(Report, rid).summary == "Owner summary."
    # the conflict form carries the new fingerprints, so saving the merged text goes through
    fresh = _bases(r.text)
    merged = {"title": "Onboarding readout", "summary": "Owner summary. Editor summary.", **fresh}
    assert ed.post(f"/p/{pid}/r/{rid}/edit", data=merged, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(Report, rid).summary == "Owner summary. Editor summary."


def test_two_saves_at_once_never_overwrite_each_other(app, client, study, new_client):
    import threading
    pid, rid = study["pid"], study["rid"]
    ed = new_client()
    join(study["ws"]["id"], ed.email, "editor")
    base = _bases(client.get(f"/p/{pid}/r/{rid}").text)
    start, codes = threading.Barrier(2), []

    def save(who, text):
        start.wait()
        codes.append(who.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Onboarding readout", "summary": text, **base},
                              follow_redirects=False).status_code)
    runs = [threading.Thread(target=save, args=a) for a in ((client, "Owner's."), (ed, "Editor's."))]
    [t.start() for t in runs]
    [t.join() for t in runs]
    assert sorted(codes) == [303, 409]  # the second one saw the first and got the conflict page


def test_several_conflicts_are_one_form(client, study):
    pid, rid = study["pid"], study["rid"]
    base = _bases(client.get(f"/p/{pid}/r/{rid}").text)
    client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Theirs", "summary": "S1", "objectives": "O1", **base})
    r = client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Mine", "summary": "S2", "objectives": "O2", **base})
    assert r.status_code == 409
    i = r.text.index('id="conflict"')
    box = r.text[i:r.text.index("</section>", i)]
    assert box.count("<form") == 1 and "Save these versions" in box
    assert all(v in box for v in ('value="Mine"', ">S2</textarea>", ">O2</textarea>"))


def test_finding_conflict_and_a_finding_removed_meanwhile(client, study):
    pid, rid, fid = study["pid"], study["rid"], study["fid"]
    page = client.get(f"/p/{pid}/r/{rid}").text
    base = _bases(page, f"/findings/{fid}")
    assert client.post(f"/p/{pid}/r/{rid}/findings/{fid}/edit",
                       data={"title": "Nobody owns the import", "body": "First note.", **base},
                       follow_redirects=False).status_code == 303
    r = client.post(f"/p/{pid}/r/{rid}/findings/{fid}/edit",
                    data={"title": "Nobody owns the import", "body": "Second note.", **base})
    assert r.status_code == 409 and "First note." in r.text and "Second note." in r.text
    client.post(f"/p/{pid}/r/{rid}/findings/{fid}/delete")
    r = client.post(f"/p/{pid}/r/{rid}/findings/{fid}/edit", data={"title": "x", "body": "y"}, follow_redirects=False)
    assert r.status_code == 303


def test_merge_rules_without_a_form():
    class Obj:
        summary = "now"
    fp = reports.fingerprint
    assert reports._merge(Obj, "summary", "mine", None) == "save"          # the API: last save wins
    assert reports._merge(Obj, "summary", "mine", {"summary": fp("now")}) == "save"
    assert reports._merge(Obj, "summary", "mine", {"summary": fp("older")}) == "conflict"
    assert reports._merge(Obj, "summary", "now", {"summary": fp("older")}) == "keep"
    assert reports._merge(Obj, "summary", "older", {"summary": fp("older")}) == "keep"  # untouched by me


# --- templates ------------------------------------------------------------------------------------------

def test_built_in_template_and_saving_your_own(client, study):
    pid, rid = study["pid"], study["rid"]
    page = client.get(f"/p/{pid}/reports").text
    assert "Usability test" in page and "A blank report" in page
    new = _report(client, pid, "Checkout usability", template="usability-test")
    with SessionLocal() as db:
        r = db.get(Report, new)
        assert r.objectives and r.limitations
    r = client.post(f"/p/{pid}/r/{rid}/template", data={"name": "Our onboarding readout", "scope": "workspace"},
                    follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        t = db.scalar(select(ReportTemplate).where(ReportTemplate.name == "Our onboarding readout"))
        assert t.project_id is None and t.sections["summary"] == "Import is slow."
        assert t.findings == [{"title": "Nobody owns the import", "body": ""}]  # never the quotes
        tid = str(t.id)
    # offered in another project of the same workspace
    other = client.post(f"/api/v1/workspaces/{study['ws']['id']}/projects", json={"name": "Second"}).json()
    assert "Our onboarding readout" in client.get(f"/p/{other['id']}/reports").text
    made = _report(client, other["id"], "Second readout", template=tid)
    page = client.get(f"/p/{other['id']}/r/{made}").text
    assert "Nobody owns the import" in page and "the import took three weeks" not in page
    # deleting the template leaves reports made from it alone
    assert client.post(f"/p/{pid}/report-templates/{tid}/delete", follow_redirects=False).status_code == 303
    assert "Nobody owns the import" in client.get(f"/p/{other['id']}/r/{made}").text


def test_private_project_template_stays_in_it(client, study):
    pid, rid = study["pid"], study["rid"]
    assert client.post(f"/p/{pid}/private", follow_redirects=False).status_code == 303
    client.post(f"/p/{pid}/r/{rid}/template", data={"name": "Secret shape", "scope": "workspace"})
    with SessionLocal() as db:
        t = db.scalar(select(ReportTemplate).where(ReportTemplate.name == "Secret shape"))
        assert str(t.project_id) == pid
    other = client.post(f"/api/v1/workspaces/{study['ws']['id']}/projects", json={"name": "Open one"}).json()
    assert "Secret shape" not in client.get(f"/p/{other['id']}/reports").text
    r = client.post(f"/p/{other['id']}/reports", data={"title": "Try", "template": str(t.id)},
                    follow_redirects=False)
    assert r.status_code == 303 and "/r/" not in r.headers["location"]
    with SessionLocal() as db:
        assert db.scalar(select(Report).where(Report.title == "Try")) is None


def test_viewer_cannot_save_or_delete_templates(client, study, new_client):
    vi = new_client()
    join(study["ws"]["id"], vi.email, "viewer")
    pid, rid = study["pid"], study["rid"]
    assert vi.post(f"/p/{pid}/r/{rid}/template", data={"name": "Nope"}).status_code == 403
    assert "Save as a template" not in vi.get(f"/p/{pid}/r/{rid}").text


# --- sharing --------------------------------------------------------------------------------------------

def _turn_on(client, ws):
    r = client.post(f"/w/{ws['slug']}/settings/report-sharing", data={"on": "on"}, follow_redirects=False)
    assert r.status_code == 303


def _share(client, pid, rid, **data):
    r = client.post(f"/p/{pid}/r/{rid}/share", data=data)
    assert r.status_code == 200, r.text
    return re.search(r"http://testserver(/s/[A-Za-z0-9_-]+)", r.text).group(1)


def test_sharing_is_off_until_an_owner_turns_it_on(client, study, new_client):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    with SessionLocal() as db:
        assert db.get(Workspace, ws["id"]).report_sharing is False
    r = client.post(f"/p/{pid}/r/{rid}/share", data={"label": "Board"})
    assert r.status_code == 400 and "is off. A workspace owner can turn it on" in r.text
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    assert ed.post(f"/w/{ws['slug']}/settings/report-sharing", data={"on": "on"}).status_code in (403, 404)
    _turn_on(client, ws)
    assert "Turn off sharing" in client.get(f"/w/{ws['slug']}/settings").text
    with SessionLocal() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.workspace_id == ws["id"],
                                                  AuditEvent.action == "report_sharing.turned_on"))


def test_a_link_shows_the_report_hides_names_and_logs_every_view(app, client, study):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    _turn_on(client, ws)
    path = _share(client, pid, rid, label="Board", expires="30")
    visitor = _anon(app)
    r = visitor.get(path)
    assert r.status_code == 200
    assert "Onboarding readout" in r.text and "the import took three weeks" in r.text
    assert "Mina Park" not in r.text and "Participant 1" in r.text and "Interview S1" in r.text
    assert f"/p/{pid}" not in r.text  # no links back into the workspace
    assert r.headers["x-robots-tag"].startswith("noindex") and r.headers["referrer-policy"] == "no-referrer"
    visitor.get(path)
    with SessionLocal() as db:
        share = db.scalar(select(ReportShare).where(ReportShare.report_id == rid))
        assert share.views == 2 and share.token_hash != path.rsplit("/", 1)[1]
        assert len(db.scalars(select(ReportShareView).where(ReportShareView.share_id == share.id)).all()) == 2
        assert share.expires_at > datetime.now(timezone.utc) + timedelta(days=29)
    page = client.get(f"/p/{pid}/r/{rid}/share").text
    assert "Board" in page and "Working" in page and path not in page  # the link is shown once only


def test_names_can_be_shown_on_purpose(app, client, study):
    _turn_on(client, study["ws"])
    path = _share(client, study["pid"], study["rid"], names="on")
    assert "Mina Park" in _anon(app).get(path).text


def test_password_lockout_and_cookie(app, client, study):
    _turn_on(client, study["ws"])
    r = client.post(f"/p/{study['pid']}/r/{study['rid']}/share", data={"password": "short"})
    assert r.status_code == 400
    path = _share(client, study["pid"], study["rid"], password="long enough secret")
    v = _anon(app)
    assert "This report has a password" in v.get(path).text
    assert v.post(path, data={"password": "wrong one"}).status_code == 403
    r = v.post(path, data={"password": "long enough secret"}, follow_redirects=False)
    assert r.status_code == 303
    assert "Onboarding readout" in v.get(path).text
    other = _anon(app)
    for _ in range(report_shares.LOCK_AFTER):
        other.post(path, data={"password": "guess"})
    r = other.post(path, data={"password": "long enough secret"})
    assert r.status_code == 429 and "Too many wrong passwords" in r.text


def test_revoke_expiry_delete_and_switch_off_all_stop_links(app, client, study):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    _turn_on(client, ws)
    v = _anon(app)
    a = _share(client, pid, rid, label="A")
    with SessionLocal() as db:
        sid = db.scalar(select(ReportShare.id).where(ReportShare.report_id == rid, ReportShare.label == "A"))
    client.post(f"/p/{pid}/r/{rid}/share/{sid}/revoke")
    r = v.get(a)
    assert r.status_code == 404 and "isn't available" in r.text and "Onboarding" not in r.text

    b = _share(client, pid, rid, label="B", expires="1")
    with SessionLocal() as db:
        s = db.scalar(select(ReportShare).where(ReportShare.label == "B", ReportShare.report_id == rid))
        s.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert v.get(b).status_code == 404

    c = _share(client, pid, rid, label="C")
    client.post(f"/w/{ws['slug']}/settings/report-sharing", data={"on": ""})
    assert v.get(c).status_code == 404
    _turn_on(client, ws)
    assert v.get(c).status_code == 404  # links that stopped never come back

    d = _share(client, pid, rid, label="D")
    client.post(f"/p/{pid}/r/{rid}/delete")
    assert v.get(d).status_code == 404
    assert _anon(app).get("/s/not-a-real-token").status_code == 404


def test_a_project_restored_from_the_bin_keeps_its_links_stopped(app, client, study):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    _turn_on(client, ws)
    link = _share(client, pid, rid, label="Board")
    assert _anon(app).get(link).status_code == 200
    assert client.delete(f"/api/v1/projects/{pid}").status_code == 204
    assert _anon(app).get(link).status_code == 404
    bin_ = client.get(f"/api/v1/workspaces/{ws['id']}/bin").json()
    entry = next(e for e in bin_ if e["item_id"] == pid)
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{entry['id']}/restore").status_code == 200
    assert client.get(f"/p/{pid}/r/{rid}").status_code == 200  # the report is back
    assert _anon(app).get(link).status_code == 404  # its public link is not


def test_who_may_share(app, client, study, new_client):
    pid, rid, ws = study["pid"], study["rid"], study["ws"]
    _turn_on(client, ws)
    vi, ed, stranger = new_client(), new_client(), new_client()
    join(ws["id"], vi.email, "viewer")
    join(ws["id"], ed.email, "editor")
    assert vi.get(f"/p/{pid}/r/{rid}/share").status_code == 403
    assert vi.post(f"/p/{pid}/r/{rid}/share", data={}).status_code == 403
    assert stranger.get(f"/p/{pid}/r/{rid}/share").status_code == 404
    assert _anon(app).post(f"/p/{pid}/r/{rid}/share", data={}, follow_redirects=False).status_code in (303, 401)
    assert _share(ed, pid, rid, label="From editor")
    # a private project: an editor not on it can't reach the report, so can't share it
    client.post(f"/p/{pid}/private")
    assert ed.get(f"/p/{pid}/r/{rid}/share").status_code == 404


def test_expired_links_free_their_place_and_odd_digits_are_refused(client, study):
    pid, rid = study["pid"], study["rid"]
    _turn_on(client, study["ws"])
    assert client.post(f"/p/{pid}/r/{rid}/share", data={"expires": "²"}).status_code == 200  # no expiry, no crash
    for i in range(report_shares.MAX_LIVE_PER_REPORT - 1):
        _share(client, pid, rid, label=f"L{i}")
    assert "up to 20 working links" in client.post(f"/p/{pid}/r/{rid}/share", data={}).text
    with SessionLocal() as db:
        s = db.scalar(select(ReportShare).where(ReportShare.report_id == rid, ReportShare.label == "L0"))
        s.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert _share(client, pid, rid, label="After one ran out")


def test_parallel_wrong_passwords_all_count(app, client, study):
    import threading
    _turn_on(client, study["ws"])
    path = _share(client, study["pid"], study["rid"], password="long enough secret")
    start = threading.Barrier(4)

    def guess():
        start.wait()
        _anon(app).post(path, data={"password": "guess"})
    runs = [threading.Thread(target=guess) for _ in range(4)]
    [t.start() for t in runs]
    [t.join() for t in runs]
    with SessionLocal() as db:
        assert db.scalar(select(ReportShare.failed_tries).where(ReportShare.report_id == study["rid"])) == 4


def test_a_nul_character_is_a_400_not_a_crash(client, study):
    pid, rid = study["pid"], study["rid"]
    r = client.post(f"/p/{pid}/r/{rid}/edit", data={"title": "Bad\x00title", "summary": "", "objectives": ""},
                    headers={"accept": "text/html"})
    assert r.status_code == 400 and "NUL" in r.text
    r = client.post(f"/p/{pid}/edit", data={"name": "a\x00b"})
    assert r.status_code == 400 and "NUL" in r.json()["detail"]  # not a browser: FastAPI's JSON
    with SessionLocal() as db:
        assert db.get(Report, rid).title == "Onboarding readout"


def test_demo_blocks_sharing():
    from app import demo_mode
    assert any(re.fullmatch(p, "/s/abc") for m, p in demo_mode.BLOCKED if m == "*")


# --- hosted plans ---------------------------------------------------------------------------------------

def test_hosted_plans_gate_templates_and_sharing(app, client, hosted, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "base_url", "http://testserver")
    monkeypatch.setattr(s, "mail_backend", "memory")
    mail.outbox.clear()
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    p = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Plan study"}).json()
    pid = p["id"]
    rid = _report(client, pid, template="discovery")  # built-in templates on every plan
    assert client.post(f"/p/{pid}/r/{rid}/template", data={"name": "Mine"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.scalar(select(ReportTemplate).where(ReportTemplate.workspace_id == ws["id"])) is None
    assert "Team plan" in client.get(f"/p/{pid}/reports").text
    r = client.post(f"/w/{ws['slug']}/settings/report-sharing", data={"on": "on"}, follow_redirects=False)
    with SessionLocal() as db:
        assert db.get(Workspace, ws["id"]).report_sharing is False
    assert client.post(f"/p/{pid}/r/{rid}/share", data={}).status_code == 400

    later = datetime.now(timezone.utc) + timedelta(seconds=2)
    put_on_plan(client, ws["id"], plan="team", sid=sid, modified=later)
    _turn_on(client, ws)
    path = _share(client, pid, rid, label="Client")
    v = _anon(app)
    assert v.get(path).status_code == 200
    mail.outbox.clear()
    # back to Starter: the link stops at once and the owner is told
    put_on_plan(client, ws["id"], plan="starter", sid=sid, modified=later + timedelta(seconds=5))
    r = v.get(path)
    assert r.status_code == 404
    with SessionLocal() as db:
        share = db.scalar(select(ReportShare).where(ReportShare.report_id == rid))
        assert share.revoked_reason == "plan"
        assert db.scalar(select(AuditEvent).where(AuditEvent.workspace_id == ws["id"],
                                                  AuditEvent.action == "report_sharing.stopped_by_plan"))
    assert any("Shared report links" in m.subject for m in mail.outbox)
    end_plan(client, ws["id"], sid, "starter")

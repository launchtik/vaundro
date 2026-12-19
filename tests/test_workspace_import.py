"""Workspace export and re-import (app/export.py, app/workspace_import.py, docs/export-import.md).

An owner exports a workspace and loads it into an EMPTY workspace on this or another Vaundro: nothing is lost,
nothing is overwritten, everything is checked before anything is written, secrets never travel, members join only
when the owner asks, and private projects stay private.
"""
import hashlib
import io
import json
import re
import uuid
import zipfile

import pytest
from sqlalchemy import select, text

from app import auth, demo_mode, export, workspace_import
from app.db import SessionLocal
from app.models import (AIInstructions, AIQuestionTemplate, AIResult, AuditEvent, Collection, CollectionItem, CrossAnswer, EvidenceCheck, Notification, Project, User,
                        Workspace, WorkspaceAISettings, WorkspaceMember)
from tests.conftest import MAIN_EMAIL
from tests.helpers import api_token, make_project, signed_in_client
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401

PRIYA_BODY = "Setup took three weeks because nobody owned the import. Pricing was fine for us."
BEN_BODY = "We set it up in an afternoon. The import just worked for our team."
SECRET_BODY = "The board wants the invoicing pilot kept quiet until March."
SECRET_KEY_TEXT = "sk-ant-not-a-real-key-0123456789"


def _uid(email):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email))


def _join(ws_id, email, role):
    with SessionLocal() as db:
        auth.add_member(db, uuid.UUID(ws_id), _uid(email), role)
        db.commit()


def _hl(c, pid, tid, body, phrase, tags=()):
    s = body.index(phrase)
    r = c.post(f"/api/v1/projects/{pid}/highlights", json={"transcript_id": tid, "start_offset": s,
                                                            "end_offset": s + len(phrase), "tag_ids": list(tags)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _loc(r, pattern):
    assert r.status_code == 303, r.text
    return re.search(pattern, r.headers["location"]).group(1)


def export_zip(c, ws):
    r = c.get(f"/w/{ws['slug']}/export")
    assert r.status_code == 200, r.text
    return r.content


def do_import(c, ws, data, action="import", add_members=True):
    form = {"action": action}
    if add_members:
        form["add_members"] = "1"
    return c.post(f"/w/{ws['slug']}/import", data=form,
                  files={"file": ("export.zip", data, "application/zip")})


def rezip(data, change):
    """Unpack an export, let ``change(files)`` edit it, and pack it again with fresh checksums (a hand-made file)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    files = {n: z.read(n) for n in z.namelist()}
    change(files)
    man = json.loads(files["manifest.json"])
    man["files"] = {n: hashlib.sha256(b).hexdigest() for n, b in files.items() if n != "manifest.json"}
    files["manifest.json"] = json.dumps(man).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as w:
        for n, b in files.items():
            w.writestr(n, b)
    return out.getvalue()


def edit_json(name, fn):
    def change(files):
        d = json.loads(files[name])
        fn(d)
        files[name] = json.dumps(d).encode()
    return change


def snapshot(ws_id):
    """Everything in a workspace, described without ids, so two workspaces can be compared."""
    q = lambda sql: sorted(tuple(r) for r in db.execute(text(sql), {"w": ws_id}).all())  # noqa: E731
    with SessionLocal() as db:
        return {
            "members": q("select u.email, m.role, m.paused_role from workspace_members m join users u on u.id=m.user_id "
                         "where m.workspace_id=:w"),
            "projects": q("select name, coalesce(description,''), private from projects where workspace_id=:w"),
            "project_people": q("select p.name, u.email from project_members pm join projects p on p.id=pm.project_id "
                                "join users u on u.id=pm.user_id where p.workspace_id=:w"),
            "tags": q("select t.name, coalesce(p.name,''), coalesce(t.color,''), coalesce(t.description,'') from tags t "
                      "left join projects p on p.id=t.project_id where t.workspace_id=:w"),
            "transcripts": q("select p.name, t.title, coalesce(t.participant,''), t.body, coalesce(t.recording_url,''), "
                             "coalesce(t.segments::text,''), t.created_at from transcripts t join projects p on "
                             "p.id=t.project_id where p.workspace_id=:w"),
            "highlights": q("select t.title, h.text, h.start_offset, h.end_offset, coalesce(h.note,''), coalesce(("
                            "select string_agg(tg.name || '@' || coalesce(tp.name,'ws'), ',' order by tg.name, tp.name) "
                            "from highlight_tags ht join tags tg on tg.id=ht.tag_id left join projects tp on "
                            "tp.id=tg.project_id where ht.highlight_id=h.id),'') from highlights h join transcripts t "
                            "on t.id=h.transcript_id join projects p on p.id=h.project_id where p.workspace_id=:w"),
            "ai_results": q("select p.name, a.kind, coalesce(a.question,''), coalesce(t.title,'') from ai_results a "
                            "join projects p on p.id=a.project_id left join transcripts t on t.id=a.transcript_id "
                            "where p.workspace_id=:w"),
            "reports": q("select p.name, r.title, r.summary, coalesce(u.email,'') from reports r join projects p on "
                         "p.id=r.project_id left join users u on u.id=r.created_by where p.workspace_id=:w"),
            "findings": q("select r.title, f.position, f.title, f.body from report_findings f join reports r on "
                          "r.id=f.report_id join projects p on p.id=r.project_id where p.workspace_id=:w"),
            "quotes": q("select r.title, coalesce(f.title,''), rq.stance, rq.quote, coalesce(h.text,'') from report_quotes "
                        "rq join reports r on r.id=rq.report_id left join report_findings f on f.id=rq.finding_id left "
                        "join highlights h on h.id=rq.highlight_id join projects p on p.id=r.project_id "
                        "where p.workspace_id=:w"),
            "decisions": q("select p.name, d.title, d.outcome, d.status, coalesce(u.email,'') from decisions d join "
                           "projects p on p.id=d.project_id left join users u on u.id=d.created_by "
                           "where p.workspace_id=:w"),
            "evidence": q("select d.title, e.stance, e.quote, coalesce(h.text,'') from decision_evidence e join decisions d "
                          "on d.id=e.decision_id left join highlights h on h.id=e.highlight_id join projects p on "
                          "p.id=d.project_id where p.workspace_id=:w"),
            "links": q("select d.title, coalesce(r.title,''), coalesce(f.title,'') from decision_links l join decisions d "
                       "on d.id=l.decision_id left join reports r on r.id=l.report_id left join report_findings f on "
                       "f.id=l.finding_id join projects p on p.id=d.project_id where p.workspace_id=:w"),
            "history": q("select d.title, e.kind, coalesce(e.status,''), coalesce(e.actor_name,'') from decision_events e "
                         "join decisions d on d.id=e.decision_id join projects p on p.id=d.project_id "
                         "where p.workspace_id=:w"),
            "comments": q("select c.body, coalesce(u.email, c.author_name, ''), coalesce(par.body,''), "
                          "c.deleted_at is not null, coalesce(h.text, t.title, r.title, d.title) from comments c "
                          "left join users u on u.id=c.author_id left join comments par on par.id=c.parent_id "
                          "left join highlights h on h.id=c.highlight_id left join transcripts t on t.id=c.transcript_id "
                          "left join reports r on r.id=c.report_id left join decisions d on d.id=c.decision_id "
                          "join projects p on p.id=c.project_id where p.workspace_id=:w"),
            "mentions": q("select c.body, u.email from comment_mentions m join comments c on c.id=m.comment_id join "
                          "users u on u.id=m.user_id join projects p on p.id=c.project_id where p.workspace_id=:w"),
            "cross": q("select a.question, (select string_agg(p.name, ',' order by p.name) from projects p where "
                       "p.id = any(a.project_ids)) from cross_answers a where a.workspace_id=:w"),
            "checks": q("select e.claim, coalesce(d.title,''), (select string_agg(p.name, ',' order by p.name) from "
                        "projects p where p.id = any(e.project_ids)) from evidence_checks e left join decisions d on "
                        "d.id=e.decision_id where e.workspace_id=:w"),
            "searches": q("select u.email, s.name, coalesce(p.name,'') from saved_searches s join users u on "
                          "u.id=s.user_id left join projects p on p.id=s.project_id where s.workspace_id=:w"),
            "collections": q("select c.name, coalesce(c.description,''), coalesce(u.email,''), h.text from collections c "
                             "left join users u on u.id=c.created_by join collection_items i on i.collection_id=c.id "
                             "join highlights h on h.id=i.highlight_id where c.workspace_id=:w"),
            "team_ai": q("select 'note', body from ai_instructions where workspace_id=:w union all "
                         "select 'template', question from ai_question_templates where workspace_id=:w"),
            "ai_settings": q("select provider, coalesce(model,''), coalesce(base_url,'') from workspace_ai_settings "
                             "where workspace_id=:w"),
        }


@pytest.fixture(scope="module")
def source(app, client):
    """A workspace with one of everything: two members, an open and a private project, workspace and project tags
    with the same name, interviews with a recording link, highlights, saved AI results, a report with a finding and
    quotes, a decision note with evidence, a link and history, comments with a reply and mentions, an answer across
    projects, an evidence check, saved searches and AI settings with a key."""
    priya = signed_in_client(app, f"priya.{uuid.uuid4().hex[:6]}@example.com")
    ben = signed_in_client(app, f"ben.{uuid.uuid4().hex[:6]}@example.com")
    ws, proj = make_project(client, "Onboarding study")
    pid = proj["id"]
    secret = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Pilot (private)"}).json()
    _join(ws["id"], priya.email, "editor")
    _join(ws["id"], ben.email, "viewer")
    ws_tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Import", "color": "#336699"}).json()["id"]
    p_tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Import", "project_id": pid}).json()["id"]
    t1 = client.post(f"/api/v1/projects/{pid}/transcripts", json={
        "title": "Priya, first call", "participant": "Priya Rao", "body": PRIYA_BODY,
        "recording_url": "https://drive.example.com/rec/1"}).json()["id"]
    t2 = client.post(f"/api/v1/projects/{pid}/transcripts",
                     json={"title": "Ben", "participant": "Ben Ito", "body": BEN_BODY}).json()["id"]
    t3 = client.post(f"/api/v1/projects/{secret['id']}/transcripts",
                     json={"title": "Board call", "body": SECRET_BODY}).json()["id"]
    h_slow = _hl(client, pid, t1, PRIYA_BODY, "Setup took three weeks", [ws_tag, p_tag])
    h_owner = _hl(client, pid, t1, PRIYA_BODY, "nobody owned the import", [p_tag])
    h_fast = _hl(client, pid, t2, BEN_BODY, "We set it up in an afternoon")
    _hl(client, secret["id"], t3, SECRET_BODY, "kept quiet until March", [ws_tag])
    # private project, with Priya on it and Ben not
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    client.post(f"/p/{secret['id']}/people", data={"user_id": str(_uid(priya.email))})
    # a report with a finding and quotes, made by Priya
    rid = _loc(priya.post(f"/p/{pid}/reports", data={"title": "Onboarding readout"}, follow_redirects=False),
               r"/r/([0-9a-f-]{36})")
    fid = _loc(priya.post(f"/p/{pid}/r/{rid}/findings", data={"title": "Nobody owns setup", "body": "Three of four."},
                          follow_redirects=False), r"#f-([0-9a-f-]{36})")
    priya.post(f"/p/{pid}/r/{rid}/quotes", data={"h": [h_slow, h_owner], "to": fid, "stance": "supports"})
    priya.post(f"/p/{pid}/r/{rid}/quotes", data={"h": [h_fast], "to": "report", "stance": "contradicts"})
    # a decision note with evidence, a link to the report and history
    did = _loc(client.post(f"/p/{pid}/decisions", data={"title": "Name an import owner"}, follow_redirects=False),
               r"/d/([0-9a-f-]{36})")
    client.post(f"/p/{pid}/d/{did}/evidence", data={"h": [h_slow, h_owner], "stance": "supports"})
    client.post(f"/p/{pid}/d/{did}/evidence", data={"h": [h_fast], "stance": "contradicts"})
    client.post(f"/p/{pid}/d/{did}/links", data={"to": f"r:{rid}"})
    client.post(f"/p/{pid}/d/{did}/links", data={"to": f"f:{fid}"})
    # comments: Priya mentions Ben on a highlight, the owner replies, Ben comments on the report
    r = priya.post(f"/p/{pid}/comments", data={"on": f"highlight:{h_slow}", "body": f"@{ben.email} is this typical?"},
                   follow_redirects=False)
    assert r.status_code == 303, r.text
    top = _loc(r, r"#c-([0-9a-f-]{36})")
    client.post(f"/p/{pid}/comments", data={"on": f"highlight:{h_slow}", "body": "Yes, for finance teams.",
                                            "reply_to": top}, follow_redirects=False)
    ben.post(f"/p/{pid}/comments", data={"on": f"report:{rid}", "body": "Read it, makes sense."},
             follow_redirects=False)
    client.post(f"/p/{pid}/comments", data={"on": f"decision:{did}", "body": "Agreed in the Tuesday review."},
                follow_redirects=False)
    # saved searches, one per person, one scoped to the private project
    client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "import", "project": pid, "name": "Import pain"})
    priya.post(f"/w/{ws['slug']}/saved-searches", data={"q": "pilot", "project": secret["id"], "name": "Pilot"})
    with SessionLocal() as db:
        db.add(AIResult(project_id=uuid.UUID(pid), transcript_id=uuid.UUID(t1), kind="summary",
                        result={"summary": "Setup is slow.", "transcript_id": t1, "quotes": [{"highlight_id": h_slow}]},
                        provider="anthropic", model="test-model"))
        db.add(AIResult(project_id=uuid.UUID(pid), kind="answer", question="Why is setup slow?",
                        result={"answer": "Nobody owns it.", "sources": [t1, t2]}, provider="anthropic", model="m"))
        owner_id = _uid(MAIN_EMAIL)
        db.add(CrossAnswer(workspace_id=uuid.UUID(ws["id"]), asked_by=owner_id, question="What slows setup?",
                           project_ids=[uuid.UUID(pid), uuid.UUID(secret["id"])],
                           result={"answer": "Ownership.", "projects": [{"project_id": pid}, {"project_id": secret["id"]}]},
                           provider="anthropic", model="m"))
        db.add(EvidenceCheck(workspace_id=uuid.UUID(ws["id"]), asked_by=owner_id, decision_id=uuid.UUID(did),
                             claim="Teams need an import owner", project_ids=[uuid.UUID(pid)],
                             result={"evidence": [{"transcript_id": t1, "stance": "for"}]}, provider="anthropic",
                             model="m"))
        coll = Collection(workspace_id=uuid.UUID(ws["id"]), name="Setup pain", description="Across studies",
                          created_by=owner_id)
        db.add(coll)
        db.flush()
        db.add(CollectionItem(collection_id=coll.id, highlight_id=uuid.UUID(h_slow)))
        db.add(AIInstructions(workspace_id=uuid.UUID(ws["id"]), body="Call them customers."))
        db.add(AIQuestionTemplate(workspace_id=uuid.UUID(ws["id"]), question="Who owns the import?"))
        db.add(WorkspaceAISettings(workspace_id=uuid.UUID(ws["id"]), provider="openai", model="gpt-test",
                                   base_url="https://api.openai.com/v1", api_key_encrypted=SECRET_KEY_TEXT,
                                   key_hint="…6789"))
        db.commit()
    yield {"ws": ws, "pid": pid, "secret": secret, "priya": priya, "ben": ben, "t1": t1, "h_slow": h_slow,
           "rid": rid, "did": did}
    priya.close()
    ben.close()


@pytest.fixture(scope="module")
def data(client, source):
    return export_zip(client, source["ws"])


def empty_ws(c):
    return new_ws(c)


# --- the export --------------------------------------------------------------------------------------------------

def test_export_has_a_manifest_and_no_secrets(data, source):
    z = zipfile.ZipFile(io.BytesIO(data))
    man = json.loads(z.read("manifest.json"))
    assert man["format_version"] == export.FORMAT_VERSION == 2 and man["app"] == "vaundro"
    assert set(man["files"]) == set(z.namelist()) - {"manifest.json"}
    for name, digest in man["files"].items():
        assert hashlib.sha256(z.read(name)).hexdigest() == digest
    assert man["counts"]["projects"] == 2 and man["counts"]["saved_searches"] == 2
    everything = b"".join(z.read(n) for n in z.namelist())
    assert SECRET_KEY_TEXT.encode() not in everything and b"api_key" not in everything
    data_files = b"".join(z.read(n) for n in z.namelist() if n.endswith((".json", ".csv")))
    for word in (b"password", b"totp", b"secret", b"token", b"recovery"):
        assert word not in data_files.lower(), word
    with SessionLocal() as db:
        hashes = [h for h in db.scalars(select(User.password_hash)) if h]
    assert hashes and not any(h.encode() in everything for h in hashes)
    ws = json.loads(z.read("workspace.json"))
    assert ws["ai_settings"]["provider"] == "openai"
    assert {s["name"] for s in ws["saved_searches"]} == {"Import pain", "Pilot"}


def test_every_table_is_exported_or_left_out_on_purpose():
    """A new table must be added to the export (and the import), or to export.NOT_EXPORTED with the reason."""
    exported = {"workspaces", "workspace_members", "projects", "project_members", "transcripts", "highlights", "tags",
                "highlight_tags", "saved_searches", "ai_results", "cross_answers", "evidence_checks", "reports",
                "report_findings", "report_quotes", "decisions", "decision_evidence", "decision_links",
                "decision_events", "comments", "comment_mentions", "report_templates", "collections", "collection_items",
                "ai_instructions", "ai_question_templates", "project_roles", "custom_roles"}
    with SessionLocal() as db:
        tables = set(db.scalars(text("select tablename from pg_tables where schemaname = 'public'")))
    unknown = tables - exported - set(export.NOT_EXPORTED)
    assert not unknown, (f"Tables neither in the workspace export nor in export.NOT_EXPORTED: {sorted(unknown)}. "
                         "If they hold research, export them in app/export.py and import them in "
                         "app/workspace_import.py; otherwise add them to NOT_EXPORTED with the reason.")
    assert exported <= tables


# --- the round trip ----------------------------------------------------------------------------------------------

def test_round_trip_into_an_empty_workspace_on_the_same_server(client, data, source):
    target = empty_ws(client)
    page = client.get(f"/w/{target['slug']}/settings").text
    assert f'action="/w/{target["slug"]}/import"' in page
    # the check writes nothing
    r = do_import(client, target, data, action="check")
    assert r.status_code == 200 and "Ready to import" in r.text and "Nothing has been written yet" in r.text
    assert "2</strong> projects" in r.text and "1</strong> decision note" in r.text
    assert workspace_import.is_empty(SessionLocal(), SessionLocal().get(Workspace, uuid.UUID(target["id"])))
    assert snapshot(target["id"])["projects"] == []
    # the import brings everything over; every id was taken here, so all are new and references follow
    r = do_import(client, target, data)
    assert r.status_code == 200 and "Import done" in r.text, r.text
    a, b = snapshot(source["ws"]["id"]), snapshot(target["id"])
    assert a.pop("ai_settings") == b.pop("ai_settings") == [("openai", "gpt-test", "https://api.openai.com/v1")]
    for key in a:
        assert a[key] == b[key], key
    assert all(len(a[k]) for k in a), [k for k in a if not a[k]]  # the fixture really has one of everything
    with SessionLocal() as db:
        s = db.get(WorkspaceAISettings, uuid.UUID(target["id"]))
        assert s.api_key_encrypted is None  # the key never comes along
        new_pids = {str(p) for p in db.scalars(select(Project.id).where(Project.workspace_id == uuid.UUID(target["id"])))}
        assert source["pid"] not in new_pids
        # ids inside saved AI results follow the new ids
        answer = db.scalars(select(CrossAnswer).where(CrossAnswer.workspace_id == uuid.UUID(target["id"]))).one()
        assert {x["project_id"] for x in answer.result["projects"]} == new_pids
        summary = db.scalars(select(AIResult).join(Project).where(Project.workspace_id == uuid.UUID(target["id"]),
                                                                AIResult.kind == "summary")).one()
        assert summary.result["transcript_id"] == str(summary.transcript_id) != source["t1"]
        # nobody is notified about old mentions, and the import is in the activity log
        assert db.scalar(select(Notification.id).join(Project).where(
            Project.workspace_id == uuid.UUID(target["id"]))) is None
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(target["id"]))))
        assert {"workspace.imported", "member.added"} <= actions
    # the new workspace's pages work
    for proj in client.get(f"/api/v1/workspaces/{target['id']}/projects").json():
        assert client.get(f"/p/{proj['id']}").status_code == 200


def test_the_workspaces_own_ai_instructions_and_templates_are_kept(client, data):
    target = empty_ws(client)
    tid = uuid.UUID(target["id"])
    with SessionLocal() as db:  # set up before importing: the workspace still counts as empty
        db.add(AIInstructions(workspace_id=tid, body="Say participants."))
        db.add(AIQuestionTemplate(workspace_id=tid, question="who owns the import?"))
        db.commit()
    r = do_import(client, target, data)
    assert r.status_code == 200 and "Import done" in r.text, r.text
    with SessionLocal() as db:
        assert db.get(AIInstructions, tid).body == "Say participants."
        assert db.scalars(select(AIQuestionTemplate.question)
                          .where(AIQuestionTemplate.workspace_id == tid)).all() == ["who owns the import?"]


def test_private_projects_stay_private(client, data, source):
    target = empty_ws(client)
    assert do_import(client, target, data).status_code == 200
    projects = {p["name"]: p["id"] for p in client.get(f"/api/v1/workspaces/{target['id']}/projects").json()}
    secret = projects["Pilot (private)"]
    assert source["priya"].get(f"/p/{secret}").status_code == 200  # she was on it
    assert source["ben"].get(f"/p/{secret}").status_code == 404    # he wasn't
    assert "Pilot (private)" not in source["ben"].get(f"/w/{target['slug']}").text
    assert "kept quiet" not in source["ben"].get(f"/w/{target['slug']}/search", params={"q": "quiet"}).text


def test_export_delete_reimport_keeps_ids(client, app):
    ws, proj = make_project(client, "Kept ids")
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "Call", "body": BEN_BODY}).json()
    h = _hl(client, proj["id"], t["id"], BEN_BODY, "The import just worked")
    data = export_zip(client, ws)
    assert client.post(f"/w/{ws['slug']}/delete", data={"confirm": ws["slug"]}, follow_redirects=False).status_code == 303
    target = empty_ws(client)
    r = do_import(client, target, data, action="check")
    assert "already exist" not in r.text  # nothing to replace
    assert do_import(client, target, data).status_code == 200
    # old links still work
    assert client.get(f"/p/{proj['id']}/t/{t['id']}").status_code == 200
    assert client.get(f"/p/{proj['id']}/h/{h}").status_code == 200


# --- members -----------------------------------------------------------------------------------------------------

def test_members_join_only_when_the_owner_asks(client, data, source):
    target = empty_ws(client)
    r = do_import(client, target, data, add_members=False)
    assert r.status_code == 200 and "left the box unticked" in r.text
    members = {e for e, *_ in snapshot(target["id"])["members"]}
    assert members == {MAIN_EMAIL}
    # comments by people who aren't members keep their names; their saved searches stay behind
    comments = {(body, who) for body, who, *_ in snapshot(target["id"])["comments"]}
    assert ("Read it, makes sense.", source["ben"].email.split("@")[0]) in comments  # his name, not linked to him
    assert [(e, n) for e, n, _ in snapshot(target["id"])["searches"]] == [(MAIN_EMAIL, "Import pain")]
    with SessionLocal() as db:  # the search still points at the project, by its new id
        params = db.scalar(text("select params from saved_searches where workspace_id=:w"), {"w": target["id"]})
    assert snapshot_pid(target, "Onboarding study") in json.dumps(params) and source["pid"] not in json.dumps(params)
    page = client.get(f"/p/{snapshot_pid(target, 'Onboarding study')}/r/" + report_id(target)).text
    assert "Read it, makes sense." in page and "ben" in page.lower()


def test_members_outside_the_email_domains_stay_out(client, data, source):
    target = empty_ws(client)
    r = client.post(f"/w/{target['slug']}/settings/email-domains", data={"domains": "elsewhere.example"})
    assert "Saved." in r.text
    r = do_import(client, target, data)
    assert r.status_code == 200 and "outside this workspace" in r.text
    assert source["priya"].email in r.text and source["ben"].email in r.text
    assert {e for e, *_ in snapshot(target["id"])["members"]} == {MAIN_EMAIL}


def snapshot_pid(target, name):
    with SessionLocal() as db:
        return str(db.scalar(select(Project.id).where(Project.workspace_id == uuid.UUID(target["id"]),
                                                      Project.name == name)))


def report_id(target):
    with SessionLocal() as db:
        return str(db.scalar(text("select r.id from reports r join projects p on p.id=r.project_id "
                                  "where p.workspace_id=:w"), {"w": target["id"]}))


def test_people_without_an_account_here_are_listed_not_invented(client, data, source):
    nobody = f"left.{uuid.uuid4().hex[:6]}@example.com"

    def add_stranger(ws):
        ws["members"].append({"email": nobody, "name": "Left Co", "role": "editor", "paused_role": None})
    changed = rezip(data, edit_json("workspace.json", add_stranger))
    target = empty_ws(client)
    r = do_import(client, target, changed, action="check")
    assert nobody in r.text and "No account on this server yet" in r.text
    do_import(client, target, changed)
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == nobody)) is None


def test_hosted_member_limit_makes_extra_editors_viewers(client, data, source, hosted):  # noqa: F811
    target = empty_ws(client)
    put_on_plan(client, target["id"], "starter")
    from app import billing
    with SessionLocal() as db:
        limit = billing.state(db, db.get(Workspace, uuid.UUID(target["id"]))).plan.max_members
    # fill the plan's editor seats so Priya can't join as an editor
    fillers = []
    for _ in range(limit - 1):
        c = signed_in_client(client.app)
        _join(target["id"], c.email, "editor")
        fillers.append(c)
    # the workspace isn't empty of members, but is of research: still importable
    r = do_import(client, target, data, action="check")
    assert "as viewers" in r.text and source["priya"].email in r.text
    r = do_import(client, target, data)
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        m = db.get(WorkspaceMember, (uuid.UUID(target["id"]), _uid(source["priya"].email)))
        assert m.role == "viewer" and m.paused_role == "editor"
    for c in fillers:
        c.close()


# --- refusals: nothing written -----------------------------------------------------------------------------------

def test_never_into_a_workspace_with_research(client, data, source):
    r = do_import(client, source["ws"], data)
    assert r.status_code == 422 and "never mixes with or overwrites" in r.text
    assert "already has research" in client.get(f"/w/{source['ws']['slug']}/settings").text


@pytest.mark.parametrize("change, words", [
    (lambda f: f.__setitem__("workspace.json", f["workspace.json"].replace(b"Onboarding study", b"Onboarding studx")),
     "changed or damaged"),
    (lambda f: f.pop("manifest.json"), "manifest"),
])
def test_edited_or_damaged_files_are_refused(client, data, change, words):
    z = zipfile.ZipFile(io.BytesIO(data))
    files = {n: z.read(n) for n in z.namelist()}
    change(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as w:
        for n, b in files.items():
            w.writestr(n, b)
    target = empty_ws(client)
    r = do_import(client, target, out.getvalue())
    assert r.status_code == 422 and words in r.text.lower(), r.text
    assert snapshot(target["id"])["projects"] == []


@pytest.mark.parametrize("change, words", [
    (edit_json("workspace.json", lambda d: d.__setitem__("format_version", 99)), "newer"),
    (edit_json("manifest.json", lambda d: d.__setitem__("format_version", 99)), "manifest.json doesn"),
    (edit_json("workspace.json", lambda d: d["members"].append({"email": "not an email", "role": "editor"})),
     "email"),
    (edit_json("workspace.json", lambda d: d["tags"].append(dict(d["tags"][0]))), "tag"),
])
def test_bad_contents_are_refused_whole(client, data, change, words):
    target = empty_ws(client)
    r = do_import(client, target, rezip(data, change))
    assert r.status_code == 422 and words in r.text.lower(), r.text
    assert snapshot(target["id"])["projects"] == [] and snapshot(target["id"])["tags"] == []


def test_a_highlight_outside_its_interview_is_refused(client, data):
    def stretch(files):
        name = next(n for n in files if n.endswith("project.json") and b"Setup took" in files[n])
        d = json.loads(files[name])
        d["highlights"][0]["end_offset"] = 10_000
        files[name] = json.dumps(d).encode()
    target = empty_ws(client)
    r = do_import(client, target, rezip(data, stretch))
    assert r.status_code == 422 and "highlight" in r.text.lower()
    assert snapshot(target["id"])["projects"] == []


def test_not_a_zip_or_empty(client):
    target = empty_ws(client)
    assert do_import(client, target, b"").status_code == 422
    r = do_import(client, target, b"hello, not a zip")
    assert r.status_code == 422 and "zip" in r.text.lower()


def test_only_owners_can_import(client, data, source):
    target = empty_ws(client)
    _join(target["id"], source["priya"].email, "editor")
    r = source["priya"].post(f"/w/{target['slug']}/import", data={"action": "import"},
                             files={"file": ("export.zip", data, "application/zip")})
    assert r.status_code in (403, 404)
    assert snapshot(target["id"])["projects"] == []


def test_format_1_exports_still_import(client, data):
    def to_v1(files):
        files.pop("manifest.json")
        ws = json.loads(files["workspace.json"])
        ws["format_version"] = 1
        ws.pop("saved_searches", None)
        files["workspace.json"] = json.dumps(ws).encode()
        for n in [n for n in files if n.endswith("project.json")]:
            d = json.loads(files[n])
            d.pop("members", None)
            for h in d["highlights"]:
                h.pop("tag_ids", None)
            files[n] = json.dumps(d).encode()
    z = zipfile.ZipFile(io.BytesIO(data))
    files = {n: z.read(n) for n in z.namelist()}
    to_v1(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as w:
        for n, b in files.items():
            w.writestr(n, b)
    target = empty_ws(client)
    r = do_import(client, target, out.getvalue())
    assert r.status_code == 200 and "older format 1" in r.text, r.text
    snap = snapshot(target["id"])
    assert len(snap["highlights"]) == 4 and len(snap["projects"]) == 2
    # tags found by name: the project's own tag first, then the workspace's
    assert any("Import@Onboarding study" in tags for *_, tags in snap["highlights"])


# --- the API, the demo -------------------------------------------------------------------------------------------

def test_api_import(client, data, source):
    target = empty_ws(client)
    url = f"/api/v1/workspaces/{target['id']}/import"
    r = client.post(url, params={"dry_run": "true", "add_members": "true"}, files={"file": ("e.zip", data)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] is False and body["counts"]["projects"] == 2 and body["format_version"] == 2
    assert snapshot(target["id"])["projects"] == []
    read = api_token(MAIN_EMAIL, scope="read")
    r = client.post(url, files={"file": ("e.zip", data)}, headers={"Authorization": f"Bearer {read}"})
    assert r.status_code == 403
    r = client.post(url, files={"file": ("e.zip", b"nope")})
    assert r.status_code == 422 and "zip" in r.json()["detail"].lower()
    r = client.post(url, params={"add_members": "true"}, files={"file": ("e.zip", data)})
    assert r.status_code == 200 and r.json()["imported"] is True
    assert r.json()["summary"].startswith("Imported 2 projects")
    assert len(snapshot(target["id"])["highlights"]) == 4
    # a second import into the now full workspace is refused
    r = client.post(url, files={"file": ("e.zip", data)})
    assert r.status_code == 422


def test_blocked_in_the_demo():
    assert demo_mode.blocked("POST", "/w/acme/import")
    assert demo_mode.blocked("POST", "/api/v1/workspaces/x/import")

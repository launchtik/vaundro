"""Predefined automations (app/automations.py, app/automations_web.py, master plan step 70).

What the tests hold to: each automation fires once, for its own event and no other; the AI ones never run when off or
without the workspace's own AI key; only owners reach the page (non-members 404, editors and viewers 403); private
projects never reach anyone outside them; turning one on needs the plan, turning one off never does.
"""
import re
import uuid

import pytest
from sqlalchemy import select

from app import automations
from app.ai import providers, tag_suggest
from app.ai.providers import FakeProvider
from app.db import SessionLocal
from app.models import (AIResult, AuditEvent, AutomationRun, Notification, TagSuggestionRun, Transcript,
                        WorkspaceAISettings)
from tests.helpers import make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_comments import notes, person
from tests.test_email import mail_on  # noqa: F401

BODY = ("Mina: The price was a shock for our team. We almost left.\n"
        "Interviewer: What about setup?\n"
        "Mina: Setup took an afternoon. Support answered fast.\n")


@pytest.fixture
def fake_ai():
    providers.set_provider_override(lambda db, ws: FakeProvider())
    yield
    providers.set_provider_override(None)


def own_key(ws):
    """Give the workspace its own AI settings (the key is never read: tests use FakeProvider)."""
    with SessionLocal() as db:
        db.add(WorkspaceAISettings(workspace_id=uuid.UUID(ws["id"]), provider="anthropic", api_key_encrypted="sealed",
                                   key_hint="test"))
        db.commit()


def tag(client, ws, name):
    r = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": name})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def interview(client, pid, title="Call with Mina", body=BODY):
    r = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": title, "participant": "Mina", "body": body, "allow_duplicate": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def highlight(c, pid, tid, tags=(), phrase="The price was a shock for our team."):
    s = BODY.index(phrase)
    r = c.post(f"/api/v1/projects/{pid}/highlights",
               json={"transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase), "tag_ids": list(tags)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def save(client, ws, **form):
    data = {"urgent_notify": "owners", "published_notify": "everyone", "review_threshold": "5"}
    data.update({k: ("on" if v is True else v) for k, v in form.items() if v is not False})
    return client.post(f"/w/{ws['slug']}/automations", data=data, follow_redirects=False)


def runs(ws):
    with SessionLocal() as db:
        return db.scalars(select(AutomationRun).where(AutomationRun.workspace_id == uuid.UUID(ws["id"]))
                          .order_by(AutomationRun.created_at)).all()


def summaries(tid):
    with SessionLocal() as db:
        return db.scalars(select(AIResult).where(AIResult.transcript_id == uuid.UUID(tid),
                                                 AIResult.kind == "summary")).all()


def kinds(uid):
    return [n.kind for n in notes(uid)]


def transcribed(pid, title="Recorded call"):
    """An interview as the transcription worker saves it (app/transcription/jobs.py)."""
    with SessionLocal() as db:
        t = Transcript(project_id=uuid.UUID(pid), title=title, body=BODY, source="audio", source_ref="call.m4a")
        db.add(t)
        db.commit()
        return str(t.id)


# --- the page -------------------------------------------------------------------------------------------------------

def test_only_owners_reach_the_page(client, new_client):
    ws, _ = make_project(client, "Auto access")
    ed = person(new_client, ws, "editor", "Edda Lind")
    vi = person(new_client, ws, "viewer", "Vic Moss")
    outsider = new_client()
    page = client.get(f"/w/{ws['slug']}/automations")
    assert page.status_code == 200 and "Summary on upload" in page.text and "Friday digest" in page.text
    for c in (ed, vi):
        assert c.get(f"/w/{ws['slug']}/automations").status_code == 403
        assert save(c, ws, review_on=True).status_code == 403
        assert c.post(f"/w/{ws['slug']}/automations/review_on/off").status_code == 403
    assert outsider.get(f"/w/{ws['slug']}/automations").status_code == 404
    assert save(outsider, ws, review_on=True).status_code == 404
    assert client.post(f"/w/{ws['slug']}/automations/teleport/off").status_code == 404
    assert "/automations" in client.get(f"/w/{ws['slug']}/settings").text


def test_saving_is_checked_and_audited(client, new_client):
    ws, _ = make_project(client, "Auto save")
    other, _ = make_project(client, "Auto other")
    foreign = tag(client, other, "Elsewhere")
    urgent = tag(client, ws, "Urgent")
    r = save(client, ws, urgent_on=True)
    assert r.status_code == 400 and "Choose which tag is urgent" in r.text
    assert save(client, ws, urgent_on=True, urgent_tag_id=foreign).status_code == 400
    r = save(client, ws, published_on=True, published_notify="person")
    assert r.status_code == 400 and "Choose the person" in r.text
    assert save(client, ws, review_on=True, review_threshold="1").status_code == 400
    assert save(client, ws, review_on=True, review_person=str(uuid.uuid4())).status_code == 400
    with SessionLocal() as db:
        assert db.get(automations.AutomationSettings, uuid.UUID(ws["id"])) is None  # nothing was saved

    r = save(client, ws, urgent_on=True, urgent_tag_id=urgent, review_on=True, review_threshold="3")
    assert r.status_code == 303
    page = client.get(f"/w/{ws['slug']}/automations").text
    assert f'value="{urgent}" selected' in page and 'value="3"' in page
    assert client.post(f"/w/{ws['slug']}/automations/review_on/off", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        s = db.get(automations.AutomationSettings, uuid.UUID(ws["id"]))
        assert s.urgent_on and not s.review_on and s.review_threshold == 3
        evs = db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]),
                                                  AuditEvent.action.like("automations.%"))
                         .order_by(AuditEvent.created_at)).all()
    assert [e.action for e in evs] == ["automations.changed", "automations.turned_off"]
    assert "Notify on an urgent tag: off → on" in evs[0].details["changes"]
    assert "urgent_tag_id: none → Urgent" in evs[0].details["changes"]
    r = save(client, ws, urgent_on=True, urgent_tag_id=urgent, review_threshold="3")
    assert "Nothing changed" in client.get(r.headers["location"]).text


def test_the_plan_gate(client, hosted, new_client):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    page = client.get(f"/w/{ws['slug']}/automations").text
    assert "Predefined automations are on the Team and Business plans" in page
    r = save(client, ws, review_on=True)
    assert r.status_code == 400 and "Team and Business" in r.text
    put_on_plan(client, ws["id"], plan="team", sid=sid)
    assert save(client, ws, review_on=True).status_code == 303
    from datetime import datetime, timedelta, timezone
    put_on_plan(client, ws["id"], plan="starter", sid=sid, modified=datetime.now(timezone.utc) + timedelta(seconds=5))
    with SessionLocal() as db:
        from app.models import Workspace
        assert automations.live(db, db.get(Workspace, uuid.UUID(ws["id"]))) is None  # nothing fires off the plan
    # turning off is always allowed
    assert client.post(f"/w/{ws['slug']}/automations/review_on/off", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert not db.get(automations.AutomationSettings, uuid.UUID(ws["id"])).review_on


# --- AI automations -------------------------------------------------------------------------------------------------

def test_summary_on_upload(client, fake_ai):
    ws, proj = make_project(client, "Auto summary")
    pid = proj["id"]
    interview(client, pid, "Before it was on")
    assert save(client, ws, summary_on_upload=True).status_code == 303
    page = client.get(f"/w/{ws['slug']}/automations").text
    assert "Needs this workspace's own AI key" in page
    interview(client, pid, "On, but no key yet")
    assert runs(ws) == []  # never without the workspace's own key

    own_key(ws)
    assert "Needs this workspace's own AI key" not in client.get(f"/w/{ws['slug']}/automations").text
    tid = interview(client, pid, "On, with a key")
    highlight(client, pid, tid)  # not an interview: queues nothing
    got = runs(ws)
    assert [(r.kind, r.status, str(r.transcript_id)) for r in got] == [("summary", "queued", tid)]
    with SessionLocal() as db:
        assert automations.run_due(db) == 1
        assert automations.run_due(db) == 0
    assert len(summaries(tid)) == 1
    assert runs(ws)[0].status == "done" and runs(ws)[0].result_id == summaries(tid)[0].id
    assert "Summarized" in client.get(f"/w/{ws['slug']}/automations").text

    # queued, then turned off before its turn: skipped, no AI call
    tid2 = interview(client, pid, "Turned off in time")
    client.post(f"/w/{ws['slug']}/automations/summary_on_upload/off")
    with SessionLocal() as db:
        automations.run_due(db)
    assert summaries(tid2) == [] and runs(ws)[-1].status == "skipped"
    interview(client, pid, "After it was off")
    assert len(runs(ws)) == 2


def test_suggested_tags_after_transcription(client, fake_ai):
    ws, proj = make_project(client, "Auto suggest")
    pid = proj["id"]
    for name in ("Pricing", "Setup"):
        tag(client, ws, name)
    assert save(client, ws, suggest_after_transcription=True).status_code == 303

    def suggestion_runs():
        with SessionLocal() as db:
            return db.scalars(select(TagSuggestionRun).where(TagSuggestionRun.project_id == uuid.UUID(pid))
                              .order_by(TagSuggestionRun.created_at)).all()

    transcribed(pid, "No key")
    assert suggestion_runs() == []
    own_key(ws)
    interview(client, pid, "Pasted, not transcribed")
    assert suggestion_runs() == []
    tid = transcribed(pid)
    got = suggestion_runs()
    assert [(r.trigger, str(r.transcript_id)) for r in got] == [("automation", tid)]
    assert runs(ws) == []  # summary on upload is off
    with SessionLocal() as db:
        assert tag_suggest.run_due(db) == 1
    assert suggestion_runs()[0].status == "done" and suggestion_runs()[0].made > 0

    # "Suggest tags for new interviews" already covers it: one run, not two
    client.post(f"/w/{ws['slug']}/tag-suggestions", data={"on": "1"})
    transcribed(pid, "Covered twice")
    assert [r.trigger for r in suggestion_runs()][1:] == ["new_interview"]
    client.post(f"/w/{ws['slug']}/tag-suggestions", data={"on": ""})
    # turned off before its turn: not run
    transcribed(pid, "Turned off in time")
    client.post(f"/w/{ws['slug']}/automations/suggest_after_transcription/off")
    with SessionLocal() as db:
        tag_suggest.run_due(db)
    last = suggestion_runs()[-1]
    assert last.status == "failed" and "turned off" in last.error


# --- notifications --------------------------------------------------------------------------------------------------

def test_urgent_tag(client, new_client, mail_on):  # noqa: F811
    ws, proj = make_project(client, "Auto urgent")
    pid = proj["id"]
    urgent, other = tag(client, ws, "Urgent"), tag(client, ws, "Nice to have")
    ed = person(new_client, ws, "editor", "Edda Lind")
    vi = person(new_client, ws, "viewer", "Vic Moss")
    assert save(client, ws, urgent_on=True, urgent_tag_id=urgent, urgent_notify="everyone").status_code == 303
    tid = interview(client, pid)

    highlight(ed, pid, tid, [other])
    assert notes(vi.uid) == []
    hid = highlight(ed, pid, tid, [urgent], phrase="Setup took an afternoon.")
    assert kinds(vi.uid) == ["urgent"] and kinds(ed.uid) == []  # not told about their own tag
    owner_notes = [n for n in notes(client_uid(client)) if n.kind == "urgent"]
    assert len(owner_notes) == 1 and str(owner_notes[0].highlight_id) == hid

    # taken off and put back: still one notice each
    ed.patch(f"/api/v1/highlights/{hid}", json={"tag_ids": []})
    ed.patch(f"/api/v1/highlights/{hid}", json={"tag_ids": [urgent]})
    assert kinds(vi.uid) == ["urgent"]

    inbox = vi.get("/inbox").text
    assert "A highlight was tagged Urgent" in inbox and "Setup took an afternoon." in inbox
    r = vi.get(f"/inbox/{notes(vi.uid)[0].id}", follow_redirects=False)
    assert r.headers["location"] == f"/p/{pid}/h/{hid}"

    sent = [m for m in mail_on if m.to == vi.email]
    assert len(sent) == 1 and "tagged Urgent" in sent[0].subject
    assert "Setup took an afternoon" not in sent[0].body  # no quotes unless the owners allow them
    assert "/email/stop/" in sent[0].body and "List-Unsubscribe" in dict(sent[0].headers)
    stop = re.search(r"http://testserver(/email/stop/[\w.-]+)", sent[0].body).group(1)
    assert ".automation." in stop

    # who is notified: owners only
    save(client, ws, urgent_on=True, urgent_tag_id=urgent, urgent_notify="owners")
    highlight(ed, pid, tid, [urgent], phrase="Support answered fast.")
    assert kinds(vi.uid) == ["urgent"] and len([n for n in notes(client_uid(client)) if n.kind == "urgent"]) == 2


def client_uid(c):
    return c.get("/api/v1/me").json()["id"]


def test_private_projects_never_leak(client, new_client):
    ws, proj = make_project(client, "Auto private")
    pid = proj["id"]
    urgent = tag(client, ws, "Urgent")
    ed = person(new_client, ws, "editor", "Edda Lind")
    vi = person(new_client, ws, "viewer", "Vic Moss")
    assert client.post(f"/p/{pid}/private", follow_redirects=False).status_code == 303
    client.post(f"/p/{pid}/people", data={"user_id": ed.uid})
    assert save(client, ws, urgent_on=True, urgent_tag_id=urgent, urgent_notify="person", urgent_person=vi.uid,
                published_on=True, published_notify="everyone", review_on=True, review_threshold="2",
                review_person=vi.uid).status_code == 303
    t1, t2 = interview(client, pid, "One"), interview(client, pid, "Two")
    highlight(client, pid, t1, [urgent])
    highlight(client, pid, t2, [urgent])
    r = client.post(f"/p/{pid}/reports", data={"title": "Private readout"}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    client.post(f"/p/{pid}/r/{rid}/publish", data={"published": "on"})
    assert notes(vi.uid) == []  # the viewer isn't on the private project: nothing, not even the review task
    assert kinds(ed.uid) == ["published"]  # on the project, so told


def test_review_task_once_per_tag_and_project(client, new_client):
    ws, proj = make_project(client, "Auto review")
    pid = proj["id"]
    theme, other = tag(client, ws, "Onboarding pain"), tag(client, ws, "Other")
    ed = person(new_client, ws, "editor", "Edda Lind")
    assert save(client, ws, review_on=True, review_threshold="3", review_person=ed.uid).status_code == 303
    tids = [interview(client, pid, f"Call {i}") for i in range(4)]
    highlight(ed, pid, tids[0], [theme])
    highlight(ed, pid, tids[0], [theme], phrase="Setup took an afternoon.")  # same interview: still one
    highlight(ed, pid, tids[1], [theme, other])
    assert notes(ed.uid) == []
    highlight(client, pid, tids[2], [theme])
    got = notes(ed.uid)
    assert [n.kind for n in got] == ["review"] and [str(i) for i in got[0].transcript_ids] == tids[:3]
    assert notes(client_uid(client)) == [] or all(n.kind != "review" for n in notes(client_uid(client)))
    highlight(ed, pid, tids[3], [theme])
    assert kinds(ed.uid) == ["review"]  # once

    inbox = ed.get("/inbox").text
    assert "Review task: Onboarding pain now comes up in 3 interviews" in inbox
    for i in range(3):
        assert f'href="/p/{pid}/t/{tids[i]}"' in inbox
    r = ed.get(f"/inbox/{got[0].id}", follow_redirects=False)
    assert r.headers["location"] == f"/p/{pid}/highlights?tag={theme}"

    # no person chosen: the workspace's owners get it
    save(client, ws, review_on=True, review_threshold="2")
    highlight(ed, pid, tids[1], [other], phrase="Setup took an afternoon.")
    highlight(ed, pid, tids[2], [other])
    owner = [n for n in notes(client_uid(client)) if n.kind == "review"]
    assert len(owner) == 1 and kinds(ed.uid) == ["review"]


def test_report_published(client, new_client):
    ws, proj = make_project(client, "Auto report")
    pid = proj["id"]
    ed = person(new_client, ws, "editor", "Edda Lind")
    vi = person(new_client, ws, "viewer", "Vic Moss")
    r = client.post(f"/p/{pid}/reports", data={"title": "Onboarding readout"}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    ed.post(f"/p/{pid}/r/{rid}/publish", data={"published": "on"})
    assert notes(vi.uid) == []  # off
    ed.post(f"/p/{pid}/r/{rid}/publish", data={})

    assert save(client, ws, published_on=True, published_notify="everyone").status_code == 303
    ed.post(f"/p/{pid}/r/{rid}/publish", data={"published": "on"})
    assert kinds(vi.uid) == ["published"] and kinds(ed.uid) == []
    assert "Edda Lind marked the report “Onboarding readout” published" in vi.get("/inbox").text
    r = vi.get(f"/inbox/{notes(vi.uid)[0].id}", follow_redirects=False)
    assert r.headers["location"] == f"/p/{pid}/r/{rid}"
    # unpublished and published again: no second notice
    ed.post(f"/p/{pid}/r/{rid}/publish", data={})
    ed.post(f"/p/{pid}/r/{rid}/publish", data={"published": "on"})
    assert kinds(vi.uid) == ["published"]
    # one person only
    r2 = client.post(f"/p/{pid}/reports", data={"title": "Pricing readout"}, follow_redirects=False)
    rid2 = re.search(r"/r/([0-9a-f-]{36})", r2.headers["location"]).group(1)
    save(client, ws, published_on=True, published_notify="person", published_person=ed.uid)
    client.post(f"/p/{pid}/r/{rid2}/publish", data={"published": "on"})
    assert kinds(vi.uid) == ["published"] and kinds(ed.uid) == ["published"]


def test_no_automation_sessions_and_the_email_setting(client, new_client, fake_ai, mail_on):  # noqa: F811
    ws, proj = make_project(client, "Auto quiet")
    pid = proj["id"]
    own_key(ws)
    urgent = tag(client, ws, "Urgent")
    vi = person(new_client, ws, "viewer", "Vic Moss")
    assert save(client, ws, summary_on_upload=True, urgent_on=True, urgent_tag_id=urgent,
                urgent_notify="everyone").status_code == 303
    with SessionLocal() as db:  # what a whole-workspace import does
        db.info["no_automation"] = True
        db.add(Transcript(project_id=uuid.UUID(pid), title="Imported", body=BODY))
        db.commit()
    assert runs(ws) == []

    # a person who stopped automation emails still gets the inbox line
    vi.post("/account/email", data={"mention": "on", "reply": "on", "assigned": "on", "digest": "on"})
    tid = interview(client, pid)
    highlight(client, pid, tid, [urgent])
    assert kinds(vi.uid) == ["urgent"] and [m for m in mail_on if m.to == vi.email] == []
    assert 'name="automation"' in vi.get("/account/email").text


def test_background_ai_calls_hold_no_transaction(app):
    # an AI call can take minutes: a transaction open meanwhile keeps table locks a deploy's migration waits for
    from sqlalchemy import text
    seen = []

    class Slow(FakeProvider):
        def generate_json(self, **kw):
            seen.append(db.in_transaction())
            return {}

    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
        assert db.in_transaction()
        released = providers.Released(db, Slow())
        assert released.generate_json(system="s", prompt="p", schema={}) == {} and released.name == "fake"
    assert seen == [False]


def test_a_dead_ai_server_holds_up_only_its_own_workspace(client):
    # its runs wait DOWN_PAUSE; other workspaces' runs go ahead instead of queueing behind hours of timeouts
    from app.ai.providers import AIError
    dead_ws, dead_p = make_project(client, "Dead server")
    ok_ws, ok_p = make_project(client, "Fine server")
    for ws in (dead_ws, ok_ws):
        own_key(ws)
        assert save(client, ws, summary_on_upload=True).status_code == 303

    class Dead(FakeProvider):
        def generate_json(self, **kw):
            raise AIError("The AI server took too long to answer.", 504, help="ai-provider-down")

    providers.set_provider_override(lambda db, ws_id: Dead() if str(ws_id) == dead_ws["id"] else FakeProvider())
    try:
        interview(client, dead_p["id"], "First")
        interview(client, dead_p["id"], "Second")
        interview(client, ok_p["id"], "Other workspace")
        with SessionLocal() as db:
            automations.run_due(db, limit=50)
        assert [r.status for r in runs(dead_ws)] == ["failed", "queued"]
        assert [r.status for r in runs(ok_ws)] == ["done"]
    finally:
        providers.set_provider_override(None)
        providers._down.clear()

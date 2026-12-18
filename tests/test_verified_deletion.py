"""Master plan step 28: deleting a workspace or an account really removes its data.

Each test fills a workspace with one of everything (interviews, highlights, tags, reports and their old versions,
decision notes, comments and the inbox notes they made, AI results, questions across projects, evidence checks, the
AI key, a recording waiting to be transcribed, saved searches, email settings, and things in the recycle bin),
marks every piece with a word that appears nowhere else, deletes it the way a person would, and then reads every
table in the database for that word, for the workspace's id and, for an account, for the person's email and id.

What is allowed to stay, and why (the same list is on vaundro.com/data and /security):
- the activity and access logs (audit_events, transcript_views, railway_audit_events): kept at least a year, and the
  database refuses to delete younger rows;
- how many transcription hours a workspace used (transcription_usage, numbers only, no workspace attached), for
  billing;
- a hosted plan's payment record (billing_subscriptions: Polar's ids, the plan and dates, no name or email).
"""
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text

from app import auth
from app.ai.providers import FakeProvider
from app.config import get_settings
from app.db import SessionLocal
from app.models import User, WorkspaceInvite
from tests.helpers import api_token, make_project, signed_in_client
from tests.test_cross_project import use  # noqa: F401
from tests.test_downgrade_enforcement import database_tables, new_id, snapshot
from tests.test_privacy import add_member

LOGS = {"audit_events", "transcript_views", "railway_audit_events"}
# no workspace, person or words in them: what a deletion may leave behind
KEPT = LOGS | {"alembic_version"}


def tables(db):
    return db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")).all()


def found_in(*needles, skip=KEPT):
    """{table: rows} of every table that still mentions any of ``needles`` anywhere in a row (bytes included)."""
    out = {}
    with SessionLocal() as db:
        for t in tables(db):
            if t in skip:
                continue
            blobs = db.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                                    "AND table_name = :t AND data_type = 'bytea'"), {"t": t}).all()
            tests = []
            for i in range(len(needles)):
                tests.append(f"x::text ILIKE :n{i}")
                tests += [f"position(convert_to(:w{i}, 'UTF8') in x.\"{c}\") > 0" for c in blobs]
            args = {f"n{i}": f"%{n}%" for i, n in enumerate(needles)} | {f"w{i}": n for i, n in enumerate(needles)}
            n = db.scalar(text(f'SELECT count(*) FROM "{t}" x WHERE {" OR ".join(tests)}'), args)
            if n:
                out[t] = n
    return out


def fill(client, ws, word):
    """Everything a workspace can hold, each piece carrying ``word``. Returns the ids worth checking."""
    wid = ws["id"]
    p = client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": f"Study {word}"}).json()
    q = client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": f"Private {word}"}).json()
    pid = p["id"]
    body = f"I said {word} three times. {word}! And {word} again."
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": f"Call {word}", "participant": f"Pat {word}", "body": body}).json()
    client.post(f"/api/v1/projects/{q['id']}/transcripts", json={"title": f"Hidden {word}", "body": body})
    assert client.post(f"/p/{q['id']}/private", follow_redirects=False).status_code == 303
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": f"tag {word}"}).json()
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 20,
                          "tag_ids": [tag["id"]]}).json()
    # a report with a finding, a quote and an old version; a decision note with evidence
    r = client.post(f"/p/{pid}/reports", data={"title": f"Readout {word}"}, follow_redirects=False)
    rid = new_id(r.headers["location"], "r")
    r = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": f"Finding {word}", "body": word},
                    follow_redirects=False)
    fid = r.headers["location"].split("#f-")[1]
    client.post(f"/p/{pid}/r/{rid}/quotes", data={"h": [h["id"]], "to": fid, "stance": "supports"})
    client.post(f"/p/{pid}/r/{rid}/edit", data={"title": f"Readout {word} v2", "summary": word, "objectives": "",
                                                "limitations": "", "recommendations": ""})
    r = client.post(f"/p/{pid}/decisions", data={"title": f"Decide {word}"}, follow_redirects=False)
    did = new_id(r.headers["location"], "d")
    client.post(f"/p/{pid}/d/{did}/evidence", data={"h": [h["id"]], "stance": "supports"})
    # comments, and the inbox note a mention makes
    r = client.post(f"/p/{pid}/comments", data={"on": f"highlight:{h['id']}", "body": f"Look {word}"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    # AI: the workspace's own key, themes, a question across projects, an evidence check
    r = client.put(f"/api/v1/workspaces/{wid}/ai-settings",
                   json={"provider": "anthropic", "api_key": f"sk-ant-{word}-key-0000"})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/v1/projects/{pid}/ai/themes").status_code == 200
    assert client.post(f"/w/{ws['slug']}/ask", data={"question": f"What about {word}?"},
                       follow_redirects=False).status_code == 303
    assert client.post(f"/w/{ws['slug']}/evidence", data={"claim": f"People say {word}"},
                       follow_redirects=False).status_code == 303
    # into the recycle bin: an interview with its highlight, and a whole project
    gone = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": f"Binned {word}", "body": body,
                                                                  "allow_duplicate": True}).json()
    client.post(f"/api/v1/projects/{pid}/highlights",
                json={"transcript_id": gone["id"], "start_offset": 0, "end_offset": 10})
    assert client.delete(f"/api/v1/projects/{pid}/transcripts/{gone['id']}").status_code == 204
    gp = client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": f"Binned project {word}"}).json()
    client.post(f"/api/v1/projects/{gp['id']}/transcripts", json={"title": f"In it {word}", "body": body})
    assert client.delete(f"/api/v1/projects/{gp['id']}").status_code == 204
    # a recording waiting to be transcribed, a saved search, the workspace's email settings
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == client.email))
        job = db.scalar(text("INSERT INTO transcription_jobs (project_id, created_by, title, participant, filename, "
                             "model, status) VALUES (:p, :u, :t, :t, :f, 'base', 'queued') RETURNING id"),
                        {"p": pid, "u": uid, "t": f"Recording {word}", "f": f"{word}.m4a"})
        db.execute(text("INSERT INTO transcription_audio (job_id, seq, data) VALUES (:j, 0, :d)"),
                   {"j": job, "d": f"audio bytes {word}".encode()})
        db.execute(text("INSERT INTO saved_searches (user_id, workspace_id, project_id, name, params) "
                        "VALUES (:u, :w, :p, :n, CAST(:q AS jsonb))"),
                   {"u": uid, "w": wid, "p": pid, "n": f"Search {word}", "q": f'{{"q": "{word}"}}'})
        db.execute(text("INSERT INTO workspace_email_settings (workspace_id, digest_enabled, digest_audience, "
                        "digest_every_days, digest_weekday, email_quotes) VALUES (:w, true, 'everyone', 7, 0, true)"),
                   {"w": wid})
        db.execute(text("INSERT INTO digest_optouts (user_id, workspace_id) VALUES (:u, :w)"), {"u": uid, "w": wid})
        db.commit()
    return {"pid": pid, "tid": t["id"], "job": job}


@pytest.fixture
def fake_ai(use, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("deletion-test-secret"))  # to save a workspace key
    use(FakeProvider())


def _owner_email(client):
    return getattr(client, "email", "owner@example.com")


def test_deleting_a_workspace_removes_everything_in_it(app, client, new_client, fake_ai):
    client.email = _owner_email(client)
    word = f"wsgone{uuid.uuid4().hex[:10]}"
    ws, _ = make_project(client, f"Workspace {word}")
    ids = fill(client, ws, word)
    viewer = new_client()
    add_member(client, ws, viewer.email, "viewer")
    rows = snapshot(ws["id"])
    for table in ("transcripts", "highlights", "report_versions", "comments", "ai_results", "cross_answers",
                  "evidence_checks", "bin_items", "workspace_ai_settings", "transcription_audio", "saved_searches",
                  "workspace_email_settings", "digest_optouts", "workspace_members", "reports", "decisions"):
        assert rows.get(table), f"the test put nothing in {table}"
    assert found_in(word).keys() >= {"transcripts", "bin_items", "ai_results", "transcription_audio"}

    r = client.post(f"/w/{ws['slug']}/delete", data={"confirm": ws["slug"]}, follow_redirects=False)
    assert r.status_code == 303

    # no row that hung off the workspace is left, and the word is nowhere outside the logs
    md = database_tables()
    with SessionLocal() as db:
        for table, keys in rows.items():
            t = md.tables[table]
            pk = list(t.primary_key.columns)
            if len(pk) == 1:
                left = db.scalar(select(text("count(*)")).select_from(t).where(pk[0].in_([k[0] for k in keys])))
                assert not left, f"{left} row(s) left in {table}"
    assert found_in(word) == {}
    assert found_in(ws["id"], skip=KEPT | {"transcription_usage"}) == {}
    # the people who were in it keep their accounts
    assert viewer.get("/api/v1/me").status_code == 200
    assert client.get(f"/p/{ids['pid']}").status_code == 404


def test_deleting_an_account_removes_the_person_and_their_own_workspace(app, client, fake_ai):
    word = f"accgone{uuid.uuid4().hex[:10]}"
    email = f"{word}@example.com"
    password = "another long password"
    me = signed_in_client(app, email=email, password=password)
    me.email = email
    solo, _ = make_project(me, f"Solo {word}")
    fill(me, solo, word)
    api_token(email)  # an API token
    # a workspace someone else owns: invited by email, accepted; one more invite still waiting for this address
    client.email = _owner_email(client)
    shared, sp = make_project(client, "Shared with them")
    other, _ = make_project(client, "Invite pending")
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == client.email))
        person = db.scalar(select(User).where(User.email == email))
        inv, _ = auth.create_invite(db, uuid.UUID(shared["id"]), "editor", owner, email=email)
        auth.accept_invite(db, inv, person)
        auth.create_invite(db, uuid.UUID(other["id"]), "viewer", owner, email=email)
        uid = person.id
        # sign-in traces: a reset link, a two-factor challenge and recovery codes, email settings
        db.execute(text("INSERT INTO email_links (token_hash, user_id, purpose, email, expires_at) "
                        "VALUES (:h, :u, 'reset', :e, now() + interval '1 hour')"),
                   {"h": uuid.uuid4().hex, "u": uid, "e": email})
        db.execute(text("INSERT INTO login_challenges (token_hash, user_id, expires_at) "
                        "VALUES (:h, :u, now() + interval '5 minutes')"), {"h": uuid.uuid4().hex, "u": uid})
        db.execute(text("INSERT INTO user_recovery_codes (user_id, code_hash) VALUES (:u, :h)"),
                   {"u": uid, "h": uuid.uuid4().hex})
        db.commit()
    # what they wrote in the shared workspace belongs to that workspace and stays, without their name on it
    shared_t = me.post(f"/api/v1/projects/{sp['id']}/transcripts",
                       json={"title": "Their interview", "body": "Kept by the shared workspace."}).json()
    me.post(f"/p/{sp['id']}/comments", data={"on": f"transcript:{shared_t['id']}", "body": "Their comment"})
    assert found_in(email, str(uid))

    r = me.post("/account/delete", data={"password": password, "confirm": "delete my account"},
                follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")

    assert found_in(word) == {}, "their own workspace is gone, word for word"
    assert found_in(email, str(uid), skip=KEPT | {"billing_subscriptions"}) == {}
    page = client.get(f"/p/{sp['id']}/t/{shared_t['id']}").text
    assert "Kept by the shared workspace." in page and email not in page
    with SessionLocal() as db:
        assert db.scalar(select(WorkspaceInvite).where(WorkspaceInvite.email == email)) is None


def test_delete_buttons_say_when_backups_let_go(app, monkeypatch):
    """Next to each way of deleting: what stays, and when this server's own backups no longer have it."""
    me = signed_in_client(app, email=f"note-{uuid.uuid4().hex[:8]}@example.com", password="a long enough password")
    ws, _ = make_project(me, "Backup note")  # a fresh person, so the account page offers deletion
    pages = (f"/w/{ws['slug']}/settings", "/account", f"/w/{ws['slug']}/bin")
    for url in pages:
        assert "nightly backups keep each copy" not in me.get(url).text  # no backups set up here
    s = get_settings()
    for k, v in {"backup_s3_endpoint": "https://example.r2.cloudflarestorage.com", "backup_s3_bucket": "b",
                 "backup_s3_access_key_id": "k", "backup_s3_secret_access_key": SecretStr("s"),
                 "backup_age_recipient": "age1" + "q" * 58, "backup_keep_days": 14}.items():
        monkeypatch.setattr(s, k, v)
    for url in pages:
        page = me.get(url).text
        assert "nightly backups keep each copy for 14 days, so what you delete is gone from them too 14 days" \
               " later" in page, url
    assert "at least a year" in me.get(f"/w/{ws['slug']}/settings").text
    assert "stays only in the activity logs" in me.get("/account").text

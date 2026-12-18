"""Master plan step 23a: every downgrade rule (step 12a) holds on every surface.

One workspace is filled with everything the Team plan can make: an open and a private project, reports with old
versions, a decision note, comments with an @mention, an AI theme result, a question across projects, an evidence
check, and something in the recycle bin. Then the plan changes (Team to Starter, the subscription ends, too many
editors for Starter, a Business plan's extra workspace) and each test walks the pages, the REST API, the MCP
server, the export and the AI features, as the owner, as someone on the private project and as someone who isn't.

What each test holds the code to (the 17 Dec table):
- nothing is deleted: every row reachable from the workspace is still there afterwards;
- nothing is exposed: people who couldn't see the private project before still can't, on any surface;
- what the smaller plan doesn't include is refused, while what was made with it stays readable;
- a read-only workspace still reads, exports, deletes and gets things back from the recycle bin.
"""
import io
import json
import re
import uuid
import zipfile
from urllib.parse import unquote_plus
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError
from sqlalchemy import MetaData, select, text

from app import digest
from app.ai.providers import FakeProvider
from app.db import SessionLocal, engine
from app.models import Comment, ReportVersion, Workspace
from tests.helpers import api_token
from tests.test_billing import hosted, main_user_id, new_ws  # noqa: F401
from tests.test_billing_lifecycle import Sub, plan_state, write
from tests.test_comments import notes, person
from tests.test_cross_project import use  # noqa: F401
from tests.test_email import mail_on  # noqa: F401
from tests.test_private_projects import SECRET_WORD, fill, mcp_call, sees

# Rows a plan change is allowed to add (notices about the change, the change's own log); nothing may go.
CHANGES_ON_A_PLAN_CHANGE = {"billing_notices", "usage_seen"}


def database_tables():
    """Every table as the database has it, so tables without a model (transcription_audio) count too."""
    md = MetaData()
    md.reflect(bind=engine)
    return md


def snapshot(ws_id):
    """{table: set of primary keys} for every row reachable from the workspace through foreign keys."""
    found: dict[str, set] = {"workspaces": {(uuid.UUID(ws_id),)}}
    ids: dict[str, set] = {"workspaces": {uuid.UUID(ws_id)}}
    md = database_tables()
    with SessionLocal() as db:
        changed = True
        while changed:
            changed = False
            for t in md.sorted_tables:
                for fk in t.foreign_keys:
                    parent = fk.column.table.name
                    if parent == t.name or fk.column.name != "id" or not ids.get(parent):
                        continue
                    pk = list(t.primary_key.columns)
                    rows = {tuple(r) for r in db.execute(select(*pk).where(fk.parent.in_(ids[parent])))}
                    new = rows - found.setdefault(t.name, set())
                    if not new:
                        continue
                    found[t.name] |= new
                    changed = True
                    if "id" in t.c and len(pk) == 1:
                        ids.setdefault(t.name, set()).update(r[0] for r in new)
    return found


def nothing_deleted(before, after):
    for table, rows in before.items():
        missing = rows - after.get(table, set())
        assert not missing, f"{len(missing)} row(s) gone from {table}"
    added = {t for t in after if after[t] - before.get(t, set())} - CHANGES_ON_A_PLAN_CHANGE
    assert not added, f"rows added to {added}"


def export_text(c, ws_id):
    r = c.get(f"/api/v1/workspaces/{ws_id}/export")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def refused(r):
    """A form the plan doesn't allow: sent back with "Not saved." (the API answers 402 instead)."""
    return r.status_code == 303 and "Not saved." in unquote_plus(r.headers["location"])


def new_id(location, kind):
    return re.search(rf"/{kind}/([0-9a-f-]{{36}})", location).group(1)


def hidden_everywhere(c, s):
    """Every surface where someone not on the private project could come across it, and what each shows."""
    ws = s["ws"]
    tok = api_token(getattr(c, "email", "owner@example.com"))
    out = dict(sees(c, s))
    listed = mcp_call(tok, "list_projects", workspace=ws["slug"])
    out["mcp_list"] = any(p["name"] == "Secret study" for w in listed["workspaces"] for p in w["projects"])
    out["mcp_search"] = bool(mcp_call(tok, "search", query=SECRET_WORD, workspace=ws["slug"])["results"])
    try:
        mcp_call(tok, "get_transcript", transcript_id=s["t"]["id"])
        out["mcp_transcript"] = True
    except ToolError:
        out["mcp_transcript"] = False
    out["mcp_tags"] = f"tag-{SECRET_WORD}" in json.dumps(mcp_call(tok, "list_tags", workspace=ws["slug"]))
    out["cross_api"] = s["answer"] in c.get(f"/api/v1/workspaces/{ws['id']}/ai/answers").text
    out["cross_page"] = "Secret study" in c.get(f"/w/{ws['slug']}/ask").text
    out["evidence_api"] = s["check"] in c.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence").text
    out["evidence_page"] = "Secret study" in c.get(f"/w/{ws['slug']}/evidence").text
    out["ai_results"] = c.get(f"/api/v1/projects/{s['secret']['id']}/ai/results").status_code == 200
    out["report"] = c.get(f"/p/{s['secret']['id']}/r/{s['rid']}").status_code == 200
    out["inbox"] = "Secret study" in c.get("/inbox").text or SECRET_WORD in c.get("/inbox").text
    out["bin"] = SECRET_WORD in c.get(f"/w/{ws['slug']}/bin").text
    return out


@pytest.fixture
def full(client, hosted, new_client, use):  # noqa: F811
    """A Team workspace with one of everything; `on` is on the private project, `off` and `vi` aren't."""
    use(FakeProvider())
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "team")
    sub.send("active")
    open_p = write(client, ws["id"], "Open study").json()
    secret = write(client, ws["id"], "Secret study").json()
    fill(client, open_p, "openword")
    t, tag = fill(client, secret, SECRET_WORD)
    hid = client.get(f"/api/v1/projects/{secret['id']}/highlights").json()[0]["id"]
    on = person(new_client, ws, "editor", "Ona Reyes")
    off = person(new_client, ws, "editor", "Otto Fern")
    vi = person(new_client, ws, "viewer", "Vik Lund")
    pid = secret["id"]
    assert client.post(f"/p/{pid}/private", follow_redirects=False).status_code == 303
    assert client.post(f"/p/{pid}/people", data={"user_id": on.uid}, follow_redirects=False).status_code == 303

    # a report edited once (an old version) and a decision note with an owner, in the private project
    r = client.post(f"/p/{pid}/reports", data={"title": f"{SECRET_WORD} readout"}, follow_redirects=False)
    rid = new_id(r.headers["location"], "r")
    r = client.post(f"/p/{pid}/r/{rid}/edit", data={"title": f"{SECRET_WORD} readout v2", "summary": "Second go",
                                                    "objectives": "", "limitations": "", "recommendations": ""},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    r = client.post(f"/p/{pid}/decisions", data={"title": f"Decide on {SECRET_WORD}"}, follow_redirects=False)
    did = new_id(r.headers["location"], "d")
    # a comment that mentions Ona, and one that nobody is told about
    r = client.post(f"/p/{pid}/comments", data={"on": f"highlight:{hid}", "body": f"@Ona Reyes look at {SECRET_WORD}"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    assert len(notes(on.uid)) == 1 and notes(off.uid) == []
    # AI: themes on the private project, a question across both projects, an evidence check of both
    assert client.post(f"/api/v1/projects/{pid}/ai/themes").status_code == 200
    r = client.post(f"/w/{ws['slug']}/ask", data={"question": f"What about {SECRET_WORD}?",
                                                   "project": [open_p["id"], pid]}, follow_redirects=False)
    assert r.status_code == 303, r.text
    answer = client.get(f"/api/v1/workspaces/{ws['id']}/ai/answers").json()[0]["id"]
    r = client.post(f"/w/{ws['slug']}/evidence", data={"claim": f"People like {SECRET_WORD}",
                                                        "project": [open_p["id"], pid]}, follow_redirects=False)
    assert r.status_code == 303, r.text
    check = client.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence").json()[0]["id"]
    # something deleted into the recycle bin, from each project
    open_hl = client.get(f"/api/v1/projects/{open_p['id']}/highlights").json()[0]["id"]
    assert client.delete(f"/api/v1/projects/{open_p['id']}/highlights/{open_hl}").status_code == 204
    extra = client.post(f"/api/v1/projects/{pid}/transcripts",
                        json={"title": f"Extra {SECRET_WORD}", "body": "To the bin."}).json()
    assert client.delete(f"/api/v1/projects/{pid}/transcripts/{extra['id']}").status_code == 204

    s = {"ws": ws, "sub": sub, "open": open_p, "secret": secret, "t": t, "tag": tag, "hid": hid, "rid": rid,
         "did": did, "answer": answer, "check": check, "open_hl": open_hl, "extra": extra["id"],
         "on": on, "off": off, "vi": vi}
    owner = hidden_everywhere(client, s)
    assert all(v for k, v in owner.items() if k != "inbox"), owner  # nobody mentioned the owner
    assert all(hidden_everywhere(on, s).values()), hidden_everywhere(on, s)
    for c in (off, vi):
        assert not any(hidden_everywhere(c, s).values()), hidden_everywhere(c, s)
    s["before"] = snapshot(ws["id"])
    yield s
    sub.end()


def _bin_entry(c, ws_id, item_id):
    r = c.get(f"/api/v1/workspaces/{ws_id}/bin")
    assert r.status_code == 200, r.text
    return next(e for e in r.json() if e["item_id"] == item_id)


def _same_people_see_the_same(client, s):
    owner = hidden_everywhere(client, s)
    assert all(v for k, v in owner.items() if k != "inbox"), owner  # nobody mentioned the owner
    assert all(hidden_everywhere(s["on"], s).values()), hidden_everywhere(s["on"], s)
    for c in (s["off"], s["vi"]):
        assert not any(hidden_everywhere(c, s).values()), hidden_everywhere(c, s)


# --- Team to Starter ---------------------------------------------------------------------------------------

def test_team_to_starter(client, full):
    s = full
    ws, pid = s["ws"], s["secret"]["id"]
    s["sub"].send("active", plan="starter")
    assert plan_state(ws["id"]).plan.key == "starter"
    _same_people_see_the_same(client, s)

    # what Starter doesn't include is refused, and what was made with it stays readable
    assert SECRET_WORD in client.get(f"/p/{pid}/h/{s['hid']}").text  # the comment is still shown
    assert refused(client.post(f"/p/{pid}/comments", data={"on": f"highlight:{s['hid']}", "body": "one more"},
                               follow_redirects=False))
    with SessionLocal() as db:
        assert db.scalar(select(Comment).where(Comment.body == "one more")) is None
    assert len(notes(s["on"].uid)) == 1  # Ona's inbox keeps the mention
    assert s["answer"] in client.get(f"/w/{ws['slug']}/ask").text or "Secret study" in client.get(
        f"/w/{ws['slug']}/ask").text
    assert refused(client.post(f"/w/{ws['slug']}/ask", data={"question": "Again?"}, follow_redirects=False))
    assert len(client.get(f"/api/v1/workspaces/{ws['id']}/ai/answers").json()) == 1
    assert refused(client.post(f"/w/{ws['slug']}/evidence", data={"claim": "Again"}, follow_redirects=False))
    assert len(client.get(f"/api/v1/workspaces/{ws['id']}/ai/evidence").json()) == 1
    # version history isn't on Starter: the page says so and lists nothing, an old version won't open...
    with SessionLocal() as db:
        vid = db.scalar(select(ReportVersion.id).where(ReportVersion.report_id == uuid.UUID(s["rid"])))
    assert vid is not None
    page = client.get(f"/p/{pid}/r/{s['rid']}/history")
    assert page.status_code == 200 and f"/history/{vid}" not in page.text
    assert client.get(f"/p/{pid}/r/{s['rid']}/history/{vid}").status_code == 402
    # ...and the old versions wait for a plan that has it
    nothing_deleted(s["before"], snapshot(ws["id"]))

    # the bin works as before, private project included; Starter is writable
    e = _bin_entry(client, ws["id"], s["extra"])
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    assert client.delete(f"/api/v1/projects/{pid}/transcripts/{s['extra']}").status_code == 204

    # the owner's export still has the private project, the comments and the decision note
    out = export_text(client, ws["id"])
    assert SECRET_WORD in out and "@Ona Reyes" in out and f"Decide on {SECRET_WORD}" in out

    # back on Team: the history is there again
    s["sub"].send("active", plan="team")
    page = client.get(f"/p/{pid}/r/{s['rid']}/history")
    assert page.status_code == 200 and f"/history/{vid}" in page.text
    assert client.get(f"/p/{pid}/r/{s['rid']}/history/{vid}").status_code == 200


# --- the subscription ends -----------------------------------------------------------------------------------

def test_subscription_ends(client, full, mail_on, monkeypatch):
    s = full
    ws, pid = s["ws"], s["secret"]["id"]
    s["sub"].end()
    st = plan_state(ws["id"])
    assert st.status == "lapsed" and not st.writable
    _same_people_see_the_same(client, s)

    # reading works everywhere, for the owner and the people on the project, with a read-only token too
    tok = api_token("owner@example.com", scope="read")
    assert mcp_call(tok, "get_transcript", transcript_id=s["t"]["id"])
    for c in (client, s["on"]):
        assert c.get(f"/p/{pid}/r/{s['rid']}").status_code == 200
        assert c.get(f"/api/v1/projects/{pid}/ai/results").json()
        assert c.get(f"/w/{ws['slug']}/ask").status_code == 200
        assert c.get(f"/w/{ws['slug']}/evidence").status_code == 200
        assert SECRET_WORD in c.get(f"/p/{pid}/h/{s['hid']}").text
    assert "Secret study" in s["on"].get("/inbox").text or SECRET_WORD in s["on"].get("/inbox").text
    out = export_text(client, ws["id"])
    assert SECRET_WORD in out and "@Ona Reyes" in out

    # writing is refused on every surface, with a write token too
    h = {"Authorization": f"Bearer {api_token('owner@example.com', scope='write')}"}
    assert client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "x", "body": "y"},
                       headers=h).status_code == 402
    assert client.post(f"/api/v1/projects/{pid}/ai/themes").status_code == 402
    assert client.post(f"/api/v1/workspaces/{ws['id']}/ai/ask", json={"question": "x"}).status_code == 402
    for url, data in ((f"/w/{ws['slug']}/ask", {"question": "x"}), (f"/w/{ws['slug']}/evidence", {"claim": "x"}),
                      (f"/p/{pid}/comments", {"on": f"highlight:{s['hid']}", "body": "x"}),
                      (f"/p/{pid}/r/{s['rid']}/edit", {"title": "x"})):
        assert refused(client.post(url, data=data, follow_redirects=False)), url

    # no digest goes out for a workspace whose plan has ended
    with SessionLocal() as db:
        es = db.get(Workspace, uuid.UUID(ws["id"]))
        from app import notify_email
        st = notify_email.workspace_settings(db, es.id, create=True)
        st.digest_enabled, st.digest_weekday = True, datetime.now(timezone.utc).weekday()
        db.commit()
        monkeypatch.setattr(digest, "enabled", lambda: True)
        at = datetime.now(timezone.utc).replace(hour=23)
        sent = len(mail_on)
        digest.run(db, at)
        db.commit()
    assert len(mail_on) == sent
    with SessionLocal() as db:
        db.execute(text("DELETE FROM workspace_email_settings WHERE workspace_id = :w"), {"w": ws["id"]})
        db.commit()

    nothing_deleted(s["before"], snapshot(ws["id"]))

    # deleting still works: a comment, a bin item for good
    with SessionLocal() as db:
        cid = db.scalar(select(Comment.id).where(Comment.project_id == uuid.UUID(pid)))
    assert client.post(f"/p/{pid}/comments/{cid}/delete", follow_redirects=False).status_code == 303
    e = _bin_entry(client, ws["id"], s["open_hl"])
    assert client.delete(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}").status_code == 204


def test_the_bin_still_gives_things_back_while_read_only(client, full):
    """The bin keeps deleting what's older than its 30 days whatever the plan, so getting a thing back can't wait
    for a new plan: restoring stays allowed while the workspace is read-only, on the page and in the API."""
    s = full
    ws = s["ws"]
    s["sub"].end()
    assert not plan_state(ws["id"]).writable
    page = client.get(f"/w/{ws['slug']}/bin").text
    assert "/restore" in page
    e = _bin_entry(client, ws["id"], s["open_hl"])
    assert s["vi"].post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 403  # viewers never
    r = client.post(f"/w/{ws['slug']}/bin/{e['id']}/restore", follow_redirects=False)
    assert r.status_code == 303, r.text
    assert any(h["id"] == s["open_hl"] for h in client.get(f"/api/v1/projects/{s['open']['id']}/highlights").json())
    e = _bin_entry(client, ws["id"], s["extra"])
    assert client.post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 200
    # someone not on the private project still can't see or restore what came from it
    assert s["off"].post(f"/api/v1/workspaces/{ws['id']}/bin/{e['id']}/restore").status_code == 404


# --- too many editors for Starter ----------------------------------------------------------------------------

def test_editors_paused_by_a_smaller_plan(client, full, new_client):
    s = full
    ws, pid = s["ws"], s["secret"]["id"]
    extra = [person(new_client, ws, "editor", f"Extra Person{i}") for i in range(2)]
    tok = api_token(s["off"].email, scope="write")
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "ok"}, headers=h).status_code == 201
    s["before"] = snapshot(ws["id"])
    s["sub"].send("active", plan="starter")  # 4 editors on a 3-editor plan
    assert plan_state(ws["id"]).status == "over_members"
    keep = [s["on"].uid, extra[0].uid]  # the owner is the third of Starter's three editors
    r = client.post(f"/w/{ws['slug']}/billing/editors", data={"keep": keep}, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert plan_state(ws["id"]).writable
    # Otto's token writes nothing from the very next request, and still reads what Otto could read
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "no"}, headers=h).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ws['id']}/projects", headers=h).status_code == 200
    assert s["off"].get(f"/p/{s['open']['id']}").status_code == 200
    _same_people_see_the_same(client, s)
    nothing_deleted(s["before"], snapshot(ws["id"]))


# --- a Business plan's extra workspace -----------------------------------------------------------------------

def test_business_to_team_extra_workspace(client, full):
    s = full
    first = s["ws"]
    s["sub"].send("active", plan="business")
    other = new_ws(client)
    with SessionLocal() as db:
        sub_id = db.get(Workspace, uuid.UUID(first["id"])).billing_subscription_id
    client.post(f"/w/{other['slug']}/billing/use/{sub_id}", follow_redirects=False)
    # move everything into view: the full workspace is the extra one this time
    with SessionLocal() as db:
        w = db.get(Workspace, uuid.UUID(other["id"]))
        assert w.billing_subscription_id == sub_id
    s["before"] = snapshot(first["id"])
    s["sub"].send("active", plan="team")
    # one of the two stays active; whichever is read-only keeps everything and stays private
    states = {w["id"]: plan_state(w["id"]) for w in (first, other)}
    assert sorted(st.status for st in states.values()) == ["active", "over_workspaces"]
    _same_people_see_the_same(client, s)
    nothing_deleted(s["before"], snapshot(first["id"]))
    if states[first["id"]].status == "over_workspaces":
        assert SECRET_WORD in export_text(client, first["id"])
        assert refused(client.post(f"/w/{first['slug']}/ask", data={"question": "x"}, follow_redirects=False))
        e = _bin_entry(client, first["id"], s["open_hl"])
        assert client.post(f"/api/v1/workspaces/{first['id']}/bin/{e['id']}/restore").status_code == 200

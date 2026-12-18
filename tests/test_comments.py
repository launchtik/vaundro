"""Comments, @mentions and the inbox (app/comments.py, app/comments_web.py).

Anyone who can see a project can comment on its highlights, interviews, reports and decision notes, and reply once.
Mentions only reach people who can see the project. Writing needs the "comments" plan feature: Team and Business
on the hosted service, every self-hosted server.
"""
import io
import json
import re
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import auth, comments
from app.db import SessionLocal
from app.models import Comment, CommentMention, Notification, User, WorkspaceMember
from tests.helpers import make_project
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_plan_features import end_plan

BODY = "Setup took three weeks because nobody owned the import."


def join(ws_id, email, role, name=None):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        if name:
            u.name = name
        auth.add_member(db, ws_id, u.id, role)
        db.commit()
        return str(u.id)


def person(new_client, ws, role, name):
    c = new_client(email=f"{name.lower().replace(' ', '.')}.{uuid.uuid4().hex[:6]}@example.com")
    c.uid = join(ws["id"], c.email, role, name)
    return c


def notes(uid):
    with SessionLocal() as db:
        return db.scalars(select(Notification).where(Notification.user_id == uuid.UUID(uid))
                          .order_by(Notification.created_at)).all()


def post(c, pid, on, body, **extra):
    r = c.post(f"/p/{pid}/comments", data={"on": on, "body": body, **extra}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r


def last_comment(pid):
    with SessionLocal() as db:
        return db.scalars(select(Comment).where(Comment.project_id == uuid.UUID(pid))
                          .order_by(Comment.created_at.desc())).first()


@pytest.fixture
def study(client, new_client):
    ws, proj = make_project(client, "Comment study")
    pid = proj["id"]
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": "Mina, first call", "participant": "Mina Park", "body": BODY}).json()
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 22}).json()
    r = client.post(f"/p/{pid}/reports", data={"title": "Onboarding readout"}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    r = client.post(f"/p/{pid}/decisions", data={"title": "Name an import owner"}, follow_redirects=False)
    did = re.search(r"/d/([0-9a-f-]{36})", r.headers["location"]).group(1)
    ed = person(new_client, ws, "editor", "Priya Rao")
    vi = person(new_client, ws, "viewer", "Ben Ito")
    return {"ws": ws, "pid": pid, "tid": t["id"], "hid": h["id"], "rid": rid, "did": did, "ed": ed, "vi": vi}


# --- writing and reading -----------------------------------------------------------------------------

def test_comment_on_every_kind_of_thing(client, study):
    pid = study["pid"]
    pages = {
        f"highlight:{study['hid']}": f"/p/{pid}/h/{study['hid']}",
        f"transcript:{study['tid']}": f"/p/{pid}/t/{study['tid']}",
        f"report:{study['rid']}": f"/p/{pid}/r/{study['rid']}",
        f"decision:{study['did']}": f"/p/{pid}/d/{study['did']}",
    }
    for on, url in pages.items():
        r = post(client, pid, on, f"Note about {on.split(':')[0]}")
        assert r.headers["location"].startswith(url + "#c-")
        page = client.get(url).text
        assert f"Note about {on.split(':')[0]}" in page and 'id="comments"' in page
    # the interview shows how many comments each highlight has, and links to the highlight's page
    page = client.get(f"/p/{pid}/t/{study['tid']}").text
    assert f"/p/{pid}/h/{study['hid']}" in page and "1 comment" in page


def test_viewers_can_comment_and_reply(client, study):
    pid, vi = study["pid"], study["vi"]
    post(client, pid, f"report:{study['rid']}", "Is the import section final?")
    top = last_comment(pid)
    post(vi, pid, f"report:{study['rid']}", "Not yet, two calls left.", reply_to=str(top.id))
    reply = last_comment(pid)
    assert reply.parent_id == top.id
    # a reply to a reply joins the same thread: one level only
    post(client, pid, f"report:{study['rid']}", "Thanks.", reply_to=str(reply.id))
    assert last_comment(pid).parent_id == top.id
    # the owner of the top comment hears about the viewer's reply
    owner_id = str(top.author_id)
    assert [n.kind for n in notes(owner_id) if n.comment_id == reply.id] == ["reply"]
    # and the viewer, who is in the thread now, hears about the owner's reply
    assert any(n.kind == "reply" for n in notes(vi.uid))


def test_words_are_escaped_and_empty_or_long_comments_refused(client, study):
    pid, on = study["pid"], f"highlight:{study['hid']}"
    post(client, pid, on, "<script>alert(1)</script> line one\nline two")
    page = client.get(f"/p/{pid}/h/{study['hid']}").text
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page
    before = last_comment(pid).id
    r = post(client, pid, on, "   ")
    assert "Write something first." in client.get(r.headers["location"]).text
    r = post(client, pid, on, "x" * (comments.BODY_MAX + 1))
    assert "A comment can be up to 5,000 characters." in client.get(r.headers["location"]).text
    assert last_comment(pid).id == before


def test_comment_on_something_in_another_project_is_not_found(client, study):
    _, other = make_project(client, "Elsewhere")
    r = client.post(f"/p/{other['id']}/comments", data={"on": f"report:{study['rid']}", "body": "hi"})
    assert r.status_code == 404
    r = client.post(f"/p/{study['pid']}/comments", data={"on": "nonsense", "body": "hi"})
    assert r.status_code == 404


# --- mentions ----------------------------------------------------------------------------------------

def test_mention_by_name_email_or_menu(client, study):
    pid, ed, vi = study["pid"], study["ed"], study["vi"]
    post(client, pid, f"highlight:{study['hid']}", "@Priya Rao can you check this quote?")
    c = last_comment(pid)
    assert [n.kind for n in notes(ed.uid)] == ["mention"] and notes(vi.uid) == []
    page = client.get(f"/p/{pid}/h/{study['hid']}").text
    assert '<span class="mention"' in page and ">@Priya Rao</span>" in page
    # by email address, and case doesn't matter
    post(client, pid, f"decision:{study['did']}", f"cc @{vi.email.upper()}")
    assert len(notes(vi.uid)) == 1
    # picked from the menu: their @name goes in front of the words
    post(client, pid, f"report:{study['rid']}", "please look", mention=[vi.uid])
    assert last_comment(pid).body.startswith("@Ben Ito ")
    assert len(notes(vi.uid)) == 2
    # an email address that only looks like a mention is not one
    post(client, pid, f"report:{study['rid']}", "write to x@Priya Rao.com")
    assert len(notes(ed.uid)) == 1
    # mentioning yourself tells nobody
    post(ed, pid, f"report:{study['rid']}", "@Priya Rao note to self")
    assert len(notes(ed.uid)) == 1
    with SessionLocal() as db:
        assert {m.user_id for m in db.scalars(select(CommentMention).where(CommentMention.comment_id == c.id))} \
            == {uuid.UUID(ed.uid)}


def test_a_name_two_people_share_mentions_nobody(client, new_client, study):
    pid, ws = study["pid"], study["ws"]
    a = person(new_client, ws, "editor", "Sam Lee")
    b = person(new_client, ws, "editor", "Sam Lee")
    r = post(client, pid, f"report:{study['rid']}", "@Sam Lee what do you think?")
    assert notes(a.uid) == [] and notes(b.uid) == []
    assert "@Sam Lee fits more than one person, so nobody was mentioned there" in client.get(r.headers["location"]).text
    # the menu offers their email addresses instead, which tell them apart
    page = client.get(f"/p/{pid}/r/{study['rid']}").text
    assert a.email in page and b.email in page
    post(client, pid, f"report:{study['rid']}", f"@{a.email} what do you think?")
    assert len(notes(a.uid)) == 1 and notes(b.uid) == []


def test_editing_tells_only_people_newly_mentioned(client, study):
    pid, ed, vi = study["pid"], study["ed"], study["vi"]
    post(client, pid, f"report:{study['rid']}", "@Priya Rao first draft")
    c = last_comment(pid)
    r = client.post(f"/p/{pid}/comments/{c.id}/edit", data={"body": "@Priya Rao and @Ben Ito, second draft"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert len(notes(ed.uid)) == 1 and len(notes(vi.uid)) == 1
    client.post(f"/p/{pid}/comments/{c.id}/edit", data={"body": "@Ben Ito only"})
    client.post(f"/p/{pid}/comments/{c.id}/edit", data={"body": "@Ben Ito and @Priya Rao again"})
    assert len(notes(ed.uid)) == 1 and len(notes(vi.uid)) == 1
    page = client.get(f"/p/{pid}/r/{study['rid']}").text
    assert "edited" in page
    # nobody else can change it
    r = vi.post(f"/p/{pid}/comments/{c.id}/edit", data={"body": "mine now"})
    assert "Only the person who wrote" in r.text
    with SessionLocal() as db:
        assert db.get(Comment, c.id).body == "@Ben Ito and @Priya Rao again"


def test_people_who_cant_see_the_project_are_never_told(client, new_client, study):
    ws, pid, ed, vi = study["ws"], study["pid"], study["ed"], study["vi"]
    outsider = new_client(email=f"olga.{uuid.uuid4().hex[:6]}@example.com")
    post(client, pid, f"report:{study['rid']}", f"@{outsider.email} have a look")
    with SessionLocal() as db:
        oid = db.scalar(select(User.id).where(User.email == outsider.email))
    assert notes(str(oid)) == []
    # a private project: only the people on it can be mentioned
    assert client.post(f"/p/{pid}/private", follow_redirects=False).status_code == 303
    client.post(f"/p/{pid}/people", data={"user_id": ed.uid})
    post(client, pid, f"report:{study['rid']}", "@Priya Rao and @Ben Ito, look")
    assert len(notes(ed.uid)) == 1 and notes(vi.uid) == []
    # and the menu only offers them
    menu = client.get(f"/p/{pid}/r/{study['rid']}").text.split('class="mention-pick"')[1].split("</select>")[0]
    assert "Priya Rao" in menu and "Ben Ito" not in menu


# --- the inbox -------------------------------------------------------------------------------------

def test_inbox_lists_marks_read_and_links_back(client, study):
    pid, ed = study["pid"], study["ed"]
    post(client, pid, f"highlight:{study['hid']}", "@Priya Rao is this the right quote?")
    post(client, pid, f"decision:{study['did']}", "@Priya Rao this needs an owner")
    page = ed.get("/inbox").text
    assert "Owner mentioned you on" in page and "2 new" in page and "Comment study" in page
    assert ed.get("/").text.count('class="side-count"') == 1
    n = notes(ed.uid)[0]
    r = ed.get(f"/inbox/{n.id}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/p/{pid}/h/{study['hid']}#c-{n.comment_id}"
    assert "1 new" in ed.get("/inbox").text
    assert "this needs an owner" in ed.get("/inbox?unread=1").text
    assert "right quote" not in ed.get("/inbox?unread=1").text
    # someone else's notification is not found
    assert study["vi"].get(f"/inbox/{n.id}", follow_redirects=False).status_code == 404
    ed.post("/inbox/read")
    page = ed.get("/inbox").text
    assert "new</small>" not in page and 'class="side-count"' not in page
    assert "Nothing new." in ed.get("/inbox?unread=1").text


def test_inbox_hides_projects_you_can_no_longer_see(client, study):
    ws, pid, ed, vi = study["ws"], study["pid"], study["ed"], study["vi"]
    post(client, pid, f"report:{study['rid']}", "@Priya Rao and @Ben Ito please read")
    assert "please read" in vi.get("/inbox").text and "please read" in ed.get("/inbox").text
    client.post(f"/p/{pid}/private")
    client.post(f"/p/{pid}/people", data={"user_id": ed.uid})
    assert "please read" not in vi.get("/inbox").text
    n = notes(vi.uid)[0]
    assert vi.get(f"/inbox/{n.id}", follow_redirects=False).status_code == 404
    assert "please read" in ed.get("/inbox").text
    # leaving the workspace hides it too
    with SessionLocal() as db:
        auth.forget_project_access(db, uuid.UUID(ws["id"]), uuid.UUID(ed.uid))
        db.delete(db.get(WorkspaceMember, (uuid.UUID(ws["id"]), uuid.UUID(ed.uid))))
        db.commit()
    assert "please read" not in ed.get("/inbox").text


def test_owner_of_a_decision_is_told(client, study):
    pid, did, ed = study["pid"], study["did"], study["ed"]
    client.post(f"/p/{pid}/d/{did}/owner", data={"owner": ed.uid})
    assert [n.kind for n in notes(ed.uid)] == ["assigned"]
    assert "made you the owner of the decision note" in ed.get("/inbox").text
    # picking the same owner again, or yourself, tells nobody
    client.post(f"/p/{pid}/d/{did}/owner", data={"owner": ed.uid})
    assert len(notes(ed.uid)) == 1
    with SessionLocal() as db:
        me = db.scalar(select(User.id).where(User.name == "Owner"))
    client.post(f"/p/{pid}/d/{did}/owner", data={"owner": str(me)})
    assert all(n.kind != "assigned" for n in notes(str(me)))


# --- deleting --------------------------------------------------------------------------------------

def test_delete_own_or_as_owner(client, study):
    pid, ed, vi = study["pid"], study["ed"], study["vi"]
    post(ed, pid, f"report:{study['rid']}", "@Ben Ito first thought")
    top = last_comment(pid)
    post(vi, pid, f"report:{study['rid']}", "a reply", reply_to=str(top.id))
    reply = last_comment(pid)
    # a viewer can't delete someone else's comment
    assert vi.post(f"/p/{pid}/comments/{top.id}/delete").status_code == 403
    # the author deletes theirs: the thread keeps an empty row, the mention leaves the inbox
    assert ed.post(f"/p/{pid}/comments/{top.id}/delete", follow_redirects=False).status_code == 303
    assert notes(vi.uid) == []
    page = client.get(f"/p/{pid}/r/{study['rid']}").text
    assert "first thought" not in page and "a reply" in page
    # the workspace owner deletes the reply: logged, and the empty top comment goes with it
    assert client.post(f"/p/{pid}/comments/{reply.id}/delete", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(Comment, top.id) is None and db.get(Comment, reply.id) is None
    assert "Comment deleted by a workspace owner" in client.get(f"/w/{study['ws']['slug']}/audit").text


def test_deleting_the_thing_deletes_its_comments(client, study):
    pid = study["pid"]
    post(client, pid, f"report:{study['rid']}", "@Priya Rao bye soon")
    cid = last_comment(pid).id
    client.post(f"/p/{pid}/r/{study['rid']}/delete")
    with SessionLocal() as db:
        assert db.get(Comment, cid) is None
        assert db.scalar(select(CommentMention).where(CommentMention.comment_id == cid)) is None
    assert notes(study["ed"].uid) == []


def test_comments_are_in_the_workspace_export(client, study):
    pid = study["pid"]
    post(client, pid, f"decision:{study['did']}", "Exported words")
    r = client.get(f"/w/{study['ws']['slug']}/export")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    pj = next(n for n in z.namelist() if n.endswith("project.json") and "Comment-study" in n)
    row = next(x for x in json.loads(z.read(pj))["comments"] if x["body"] == "Exported words")
    assert row["on"] == "decision" and row["on_id"] == study["did"] and row["reply_to"] is None


# --- plans -------------------------------------------------------------------------------------------

def test_hosted_starter_has_no_comments(client, hosted, new_client):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    p = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Plans study"}).json()
    r = client.post(f"/p/{p['id']}/reports", data={"title": "Readout"}, follow_redirects=False)
    rid = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"]).group(1)
    page = client.get(f"/p/{p['id']}/r/{rid}").text
    assert "Team plan</span>" in page and 'name="body"' not in page.split('id="comments"')[1]
    r = client.post(f"/p/{p['id']}/comments", data={"on": f"report:{rid}", "body": "hi"})
    assert "Comments and @mentions are on the Team and Business plans" in r.text
    assert last_comment(p["id"]) is None

    later = datetime.now(timezone.utc) + timedelta(seconds=5)
    put_on_plan(client, ws["id"], plan="team", sid=sid, modified=later)
    post(client, p["id"], f"report:{rid}", "now we can talk")
    assert "now we can talk" in client.get(f"/p/{p['id']}/r/{rid}").text
    # after the plan ends: comments stay readable and can be deleted, but not written
    end_plan(client, ws["id"], sid, "team")
    cid = last_comment(p["id"]).id
    page = client.get(f"/p/{p['id']}/r/{rid}").text
    assert "now we can talk" in page
    client.post(f"/p/{p['id']}/comments", data={"on": f"report:{rid}", "body": "more"})
    assert last_comment(p["id"]).id == cid
    assert client.post(f"/p/{p['id']}/comments/{cid}/delete", follow_redirects=False).status_code == 303

"""Email for inbox items (app/notify_email.py), the weekly digest (app/digest.py) and their pages (app/email_web.py).

Mail goes to app.mail.outbox (MAIL_BACKEND=memory); nothing is sent. What the tests hold to:
- people get an email for a mention, a reply or a decision note they now own, unless they turned that kind off;
- every such email has a settings link and a stop link that works without signing in, and List-Unsubscribe headers;
- emails carry no comment text, highlight quotes or interview names unless a workspace owner allowed them;
- the digest is off until an owner turns it on, goes only to the people and projects it should, never twice for
  the same day, and not at all when nothing is new; on the hosted service it needs the Team or Business plan.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import digest, mail, notify_email
from app.db import SessionLocal
from app.models import AuditEvent, DigestSend, Notification, User, Workspace, WorkspaceEmailSettings
from tests.test_billing import hosted, new_ws, put_on_plan  # noqa: F401
from tests.test_comments import BODY, notes, person, post, study  # noqa: F401
from tests.test_email import mail_on  # noqa: F401


@pytest.fixture(autouse=True)
def only_this_tests_digests():
    """The database is shared by the module: turn off digests other tests left on, so run() counts are this test's."""
    with SessionLocal() as db:
        db.execute(update(WorkspaceEmailSettings).values(digest_enabled=False))
        db.commit()


def to(outbox, client):
    return [m for m in outbox if m.to == client.email]


def stop_path(m):
    found = re.search(r"http://testserver(/email/stop/[\w.-]+)", m.body)
    assert found, m.body
    return found.group(1)


def owner_settings(client, slug, **form):
    data = {"digest_audience": "everyone", "digest_every_days": "7", "digest_weekday": "0", **form}
    return client.post(f"/w/{slug}/email-settings", data=data, follow_redirects=False)


def wants(uid, kind):
    with SessionLocal() as db:
        return notify_email.wants(db, uuid.UUID(uid), kind)


def ws_settings(ws_id):
    with SessionLocal() as db:
        return notify_email.workspace_settings(db, uuid.UUID(ws_id))


def ws_slug(ws_id):
    with SessionLocal() as db:
        return db.get(Workspace, uuid.UUID(ws_id)).slug


# --- email for mentions, replies and decision notes ---------------------------------------------------------

def test_mention_email_names_who_and_where_but_not_the_words(client, study, mail_on):
    pid, ed = study["pid"], study["ed"]
    post(client, pid, f"highlight:{study['hid']}", "@Priya Rao setup took three weeks, is that right?")
    [m] = to(mail_on, ed)
    assert m.subject == "Owner mentioned you in Comment study"
    assert "mentioned you in a comment on a highlight" in m.body
    assert "three weeks" not in m.body and BODY[:20] not in m.body and "Mina" not in m.body
    [n] = notes(ed.uid)
    assert f"http://testserver/inbox/{n.id}" in m.body
    assert "http://testserver/account/email" in m.body
    headers = dict(m.headers)
    assert headers["List-Unsubscribe"] == f"<http://testserver{stop_path(m)}>"
    assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    # the headers reach the message itself
    assert mail.build(m)["List-Unsubscribe"] == headers["List-Unsubscribe"]


def test_quotes_only_when_an_owner_allows_them(client, study, mail_on):
    pid, ed = study["pid"], study["ed"]
    r = owner_settings(client, ws_slug(study["ws"]["id"]), email_quotes="on")
    assert r.status_code == 303
    post(client, pid, f"report:{study['rid']}", "@Priya Rao the readout skips the import story")
    [m] = to(mail_on, ed)
    assert "the readout skips the import story" in m.body and "Onboarding readout" in m.body


def test_reply_and_decision_owner_emails(client, study, mail_on):
    pid, ed, vi = study["pid"], study["ed"], study["vi"]
    post(vi, pid, f"report:{study['rid']}", "Who is writing the summary?")
    top = vi.get(f"/p/{pid}/r/{study['rid']}")
    cid = re.search(r'id="c-([0-9a-f-]{36})"', top.text).group(1)
    post(client, pid, f"report:{study['rid']}", "I am, by Friday", reply_to=cid)
    [m] = to(mail_on, vi)
    assert m.subject == "Owner replied in Comment study"
    assert "replied in a discussion on the report “Onboarding readout”" in m.body and "by Friday" not in m.body

    client.post(f"/p/{pid}/d/{study['did']}/owner", data={"owner": ed.uid})
    [m] = to(mail_on, ed)
    assert m.subject == "Owner made you the owner of a decision note in Comment study"
    assert "“Name an import owner”" in m.body


def test_one_email_per_discussion_in_fifteen_minutes(client, study, mail_on):
    pid, ed = study["pid"], study["ed"]
    on = f"highlight:{study['hid']}"
    post(client, pid, on, "@Priya Rao first")
    post(client, pid, on, "@Priya Rao second")
    assert len(to(mail_on, ed)) == 1 and len(notes(ed.uid)) == 2   # the inbox still has both
    # another discussion is another email
    post(client, pid, f"transcript:{study['tid']}", "@Priya Rao third")
    assert len(to(mail_on, ed)) == 2
    # once the quiet time has passed, the first discussion emails again
    with SessionLocal() as db:
        db.execute(update(Notification).values(emailed_at=datetime.now(timezone.utc) - timedelta(minutes=16)))
        db.commit()
    post(client, pid, on, "@Priya Rao fourth")
    assert len(to(mail_on, ed)) == 3


def test_turning_a_kind_off_in_settings(client, study, mail_on):
    pid, ed = study["pid"], study["ed"]
    page = ed.get("/account/email")
    assert page.status_code == 200 and 'name="mention" checked' in page.text
    r = ed.post("/account/email", data={"reply": "on", "assigned": "on", "digest": "on"}, follow_redirects=False)
    assert r.status_code == 303
    assert 'name="mention" checked' not in ed.get("/account/email").text
    post(client, pid, f"highlight:{study['hid']}", "@Priya Rao look")
    assert to(mail_on, ed) == [] and len(notes(ed.uid)) == 1   # still in the inbox
    client.post(f"/p/{pid}/d/{study['did']}/owner", data={"owner": ed.uid})
    assert len(to(mail_on, ed)) == 1


def test_no_email_without_mail_set_up_or_a_confirmed_address(client, study, mail_on, monkeypatch):
    pid, ed, vi = study["pid"], study["ed"], study["vi"]
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == uuid.UUID(vi.uid)).values(email_confirmed_at=None))
        db.commit()
    post(client, pid, f"highlight:{study['hid']}", "@Ben Ito look")
    assert to(mail_on, vi) == [] and len(notes(vi.uid)) == 1
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "mail_backend", "")
    post(client, pid, f"transcript:{study['tid']}", "@Priya Rao look")
    assert mail_on == [] and len(notes(ed.uid)) == 1
    assert "doesn't send email yet" in ed.get("/account/email").text


# --- the stop link ------------------------------------------------------------------------------------------

def test_stop_link_works_signed_out_and_only_for_its_kind(app, client, study, mail_on):
    pid, ed = study["pid"], study["ed"]
    post(client, pid, f"highlight:{study['hid']}", "@Priya Rao one")
    [m] = to(mail_on, ed)
    path = stop_path(m)
    anon = TestClient(app, headers={"origin": "http://testserver"})
    page = anon.get(path)
    assert page.status_code == 200 and "Stop these emails?" in page.text
    assert "This stops emails when someone mentions you for " + ed.email in page.text
    assert anon.post(path).status_code == 200
    assert wants(ed.uid, "mention") is False
    assert wants(ed.uid, "reply") is True
    # mentions stop; a decision note still emails
    post(client, pid, f"transcript:{study['tid']}", "@Priya Rao two")
    client.post(f"/p/{pid}/d/{study['did']}/owner", data={"owner": ed.uid})
    assert [x.subject for x in to(mail_on, ed)][1:] == ["Owner made you the owner of a decision note in Comment study"]


def test_one_click_unsubscribe_from_a_mail_app(app, client, study, mail_on):
    pid, vi = study["pid"], study["vi"]
    client.post(f"/p/{pid}/d/{study['did']}/owner", data={"owner": vi.uid})
    [m] = to(mail_on, vi)
    # a mail provider posts straight to the List-Unsubscribe address: no cookies and no Origin header
    bare = TestClient(app)
    r = bare.post(stop_path(m), data={"List-Unsubscribe": "One-Click"})
    assert r.status_code == 200 and r.text.startswith("Done.")
    assert wants(vi.uid, "assigned") is False


def test_a_changed_or_made_up_link_does_nothing(app, client, study, mail_on):
    pid, ed = study["pid"], study["ed"]
    post(client, pid, f"highlight:{study['hid']}", "@Priya Rao one")
    path = stop_path(to(mail_on, ed)[0])
    uid, what, sig = path.rsplit("/", 1)[1].split(".")
    anon = TestClient(app, headers={"origin": "http://testserver"})
    for bad in (f"{uid}.all.{sig}", f"{uid}.{what}.{sig[:-1]}x", f"{uuid.uuid4().hex}.{what}.{sig}", "nonsense"):
        assert anon.get("/email/stop/" + bad).status_code == 404
        assert anon.post("/email/stop/" + bad).status_code == 404
    assert wants(ed.uid, "mention") is True


# --- the digest -----------------------------------------------------------------------------------------------

def next_run(days=1):
    """A moment after the send hour, on a later day, so everything made in the test falls inside the digest."""
    d = datetime.now(timezone.utc).date() + timedelta(days=days)
    return datetime(d.year, d.month, d.day, digest.SEND_HOUR + 1, 5, tzinfo=timezone.utc)


def turn_on(client, ws_id, at, **form):
    r = owner_settings(client, ws_slug(ws_id), digest_enabled="on", digest_weekday=str(at.weekday()), **form)
    assert r.status_code == 303, r.text


def run(at):
    with SessionLocal() as db:
        n = digest.run(db, at)
        db.commit()
    return n


def test_digest_is_off_until_an_owner_turns_it_on(client, study, mail_on):
    at = next_run()
    assert run(at) == 0 and mail_on == []
    page = client.get(f"/w/{ws_slug(study['ws']['id'])}/settings").text
    assert 'id="email"' in page and 'name="digest_enabled">' in page.replace(" checked", "")
    turn_on(client, study["ws"]["id"], at)
    with SessionLocal() as db:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "workspace.email_settings")
                        .order_by(AuditEvent.created_at.desc())).first()
        assert ev.details["digest"] == "on" and ev.details["quotes_in_email"] == "no"
    assert "Next digest:" in client.get(f"/w/{ws_slug(study['ws']['id'])}/settings").text


def test_digest_says_what_is_new_without_interview_text(client, study, mail_on):
    at = next_run()
    pid = study["pid"]
    tag = client.post(f"/api/v1/workspaces/{study['ws']['id']}/tags", json={"name": "Import pain"}).json()
    assert client.put(f"/api/v1/projects/{pid}/highlights/{study['hid']}/tags/{tag['id']}").status_code == 200
    client.post(f"/p/{pid}/d/{study['did']}/owner", data={"owner": study["ed"].uid})
    mail_on.clear()
    turn_on(client, study["ws"]["id"], at)
    assert run(at) == 3   # owner, editor, viewer
    [m] = to(mail_on, study["ed"])
    assert m.subject.endswith("this week: 1 new interview, 1 new highlight")
    assert "Comment study\n- 1 new interview, 1 new highlight, 1 new report, 1 new decision note" in m.body
    assert "Most tagged: Import pain (1 highlight · 1 interview · 1 participant)" in m.body
    assert "Decision notes still proposed: 1. Yours: “Name an import owner”" in m.body
    assert "Mina" not in m.body and BODY[:20] not in m.body
    assert "Quotes and interview names stay in" in m.body
    assert dict(m.headers)["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    # the same day never goes twice, even if the check runs again
    assert run(at) == 0 and run(at + timedelta(hours=3)) == 0
    with SessionLocal() as db:
        assert db.scalar(select(WorkspaceEmailSettings.last_sent_on)
                         .where(WorkspaceEmailSettings.workspace_id == uuid.UUID(study["ws"]["id"]))) == at.date()
        assert len(db.scalars(select(DigestSend).where(
            DigestSend.workspace_id == uuid.UUID(study["ws"]["id"]))).all()) == 3


def test_digest_quotes_when_allowed(client, study, mail_on):
    at = next_run()
    turn_on(client, study["ws"]["id"], at, email_quotes="on")
    run(at)
    m = to(mail_on, study["ed"])[0]
    assert "Interviews: Mina, first call" in m.body and f"“{BODY[:22]}”" in m.body


def test_digest_audience_privacy_and_opt_out(client, study, mail_on):
    at = next_run()
    ed, vi = study["ed"], study["vi"]
    turn_on(client, study["ws"]["id"], at, digest_audience="editors")
    # the editor stops this workspace's digest from their settings page
    with SessionLocal() as db:
        wid = uuid.UUID(study["ws"]["id"])
    page = ed.get("/account/email").text
    assert f'name="ws-{wid}" checked' in page
    ed.post("/account/email", data={"mention": "on", "reply": "on", "assigned": "on", "digest": "on"})
    run(at)
    assert to(mail_on, ed) == [] and to(mail_on, vi) == []   # opted out; not in the audience
    assert len(mail_on) == 1                                  # the owner's copy


def test_private_projects_stay_out_of_other_peoples_digests(client, study, mail_on):
    at = next_run()
    pid, ed = study["pid"], study["ed"]
    assert client.post(f"/p/{pid}/private", follow_redirects=False).status_code == 303
    turn_on(client, study["ws"]["id"], at)
    run(at)
    assert to(mail_on, ed) == []                 # nothing new in a project they can see: no email at all
    assert len(mail_on) == 1 and "Comment study" in mail_on[0].body


def test_digest_stop_link_stops_only_that_workspace(app, client, study, mail_on):
    at = next_run()
    ed = study["ed"]
    turn_on(client, study["ws"]["id"], at)
    run(at)
    m = to(mail_on, ed)[0]
    anon = TestClient(app, headers={"origin": "http://testserver"})
    assert f"This stops the digest of {study['ws']['name']} for {ed.email}" in anon.get(stop_path(m)).text
    anon.post(stop_path(m))
    with SessionLocal() as db:
        assert notify_email.wants_digest(db, uuid.UUID(ed.uid), uuid.UUID(study["ws"]["id"])) is False
        assert notify_email.wants_digest(db, uuid.UUID(ed.uid), uuid.uuid4()) is True
    later = at + timedelta(days=7)
    mail_on.clear()
    run(later)
    assert to(mail_on, ed) == []


def test_digest_waits_for_its_day_and_nothing_new_sends_nothing(client, study, mail_on):
    at = next_run()
    turn_on(client, study["ws"]["id"], at, digest_every_days="14")
    assert run(at - timedelta(days=1)) == 0                       # not its weekday
    assert run(at.replace(hour=digest.SEND_HOUR - 1)) == 0       # its day, before the hour
    assert run(at) == 3
    assert run(at + timedelta(days=7)) == 0                      # every two weeks
    mail_on.clear()
    assert run(at + timedelta(days=14)) == 0 and mail_on == []   # due, but nothing is new since


def test_preview_goes_only_to_the_owner_who_asked(client, study, mail_on):
    slug = ws_slug(study["ws"]["id"])
    r = client.post(f"/w/{slug}/digest/preview", follow_redirects=False)
    assert r.status_code == 303
    [m] = mail_on
    assert m.subject.startswith("Preview: ") and "you asked for a preview" in m.body
    assert study["ed"].post(f"/w/{slug}/digest/preview").status_code in (403, 404)


def test_hosted_digest_needs_team(client, hosted, mail_on):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan="starter")
    page = client.get(f"/w/{ws['slug']}/settings").text
    assert "Team plan</span>" in page.split('id="email"')[1]
    r = client.post(f"/w/{ws['slug']}/email-settings", data={"digest_enabled": "on", "digest_audience": "everyone",
                                                           "digest_every_days": "7", "digest_weekday": "0"})
    assert "on the Team and Business plans" in r.text
    assert ws_settings(ws["id"]).digest_enabled is False
    later = datetime.now(timezone.utc) + timedelta(seconds=5)
    put_on_plan(client, ws["id"], plan="team", sid=sid, modified=later)
    assert owner_settings(client, ws["slug"], digest_enabled="on").status_code == 303
    assert ws_settings(ws["id"]).digest_enabled is True


def test_next_send_date():
    s = WorkspaceEmailSettings(digest_enabled=True, digest_every_days=7, digest_weekday=2, last_sent_on=None)
    wed_early = datetime(2027, 1, 6, 3, tzinfo=timezone.utc)   # a Wednesday
    assert digest.next_send(s, wed_early) == wed_early.date()
    s.last_sent_on = wed_early.date()
    assert digest.next_send(s, wed_early.replace(hour=9)).isoformat() == "2027-01-13"
    s.digest_every_days = 14
    assert digest.next_send(s, wed_early.replace(hour=9)).isoformat() == "2027-01-20"
    s.digest_enabled = False
    assert digest.next_send(s) is None


def test_tags_back_after_a_quiet_month(client, study, mail_on):
    from app.models import Highlight
    at = next_run()
    pid, wid = study["pid"], study["ws"]["id"]
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Pricing"}).json()
    client.put(f"/api/v1/projects/{pid}/highlights/{study['hid']}/tags/{tag['id']}")
    with SessionLocal() as db:   # that highlight is from two months ago
        db.execute(update(Highlight).where(Highlight.id == uuid.UUID(study["hid"]))
                   .values(created_at=datetime.now(timezone.utc) - timedelta(days=60)))
        db.commit()
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": study["tid"], "start_offset": 23, "end_offset": 40}).json()
    client.put(f"/api/v1/projects/{pid}/highlights/{h['id']}/tags/{tag['id']}")
    turn_on(client, wid, at)
    run(at)
    assert "Back after a quiet month: Pricing" in to(mail_on, study["ed"])[0].body

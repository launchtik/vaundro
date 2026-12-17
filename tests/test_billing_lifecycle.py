"""A hosted subscription from trial to expiry, and what every plan change does to the data in a workspace.

The rule these tests hold the billing code to: a subscription change never silently exposes or deletes
customer data. Ending or shrinking a plan only refuses new changes; what is there stays there, private
projects stay private, and owners can always read, export, narrow access and manage billing.

Polar is never called (``polar.send`` is a fake); its webhooks are signed and posted like the real ones.
"""
import io
import itertools
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app import billing
from app.billing import ratelimit, usage
from app.config import get_settings
from app.db import SessionLocal
from app.models import (BillingSubscription, Highlight, Project, Transcript, TranscriptionUsage, User,
                        Workspace)
from tests.helpers import api_token
from tests.test_billing import hosted, main_user_id, new_ws, send_webhook, sub_event  # noqa: F401
from tests.test_email import mail_on  # noqa: F401
from tests.test_private_projects import SECRET_WORD, fill, join, sees

_clock = itertools.count(1)


class Sub:
    """One Polar subscription in a test: each event is a little newer than the one before, as Polar's are."""

    def __init__(self, client, ws_id, plan="team", *, user_id=None):
        self.client, self.ws_id, self.plan = client, ws_id, plan
        self.user_id = user_id or main_user_id()
        self.sid = f"sub_life_{next(_clock)}_{datetime.now().timestamp():.0f}"
        self.start = datetime.now(timezone.utc).replace(microsecond=0)
        self.base = datetime.now(timezone.utc)

    def send(self, status="active", *, plan=None, cancel=False, period_start=None, ended=False):
        self.plan = plan or self.plan
        ev = sub_event(self.ws_id, sid=self.sid, plan=self.plan, status=status, cancel=cancel,
                       user_id=self.user_id, period_start=period_start or self.start,
                       modified=self.base + timedelta(seconds=next(_clock)))
        if ended:
            ev["data"]["ended_at"] = datetime.now(timezone.utc).isoformat()
        r = send_webhook(self.client, ev)
        assert r.status_code == 202, r.text
        return r

    def end(self):
        return self.send("canceled", ended=True)


def plan_state(ws_id):
    with SessionLocal() as db:
        return billing.state(db, db.get(Workspace, ws_id))


def write(c, ws_id, name="Study"):
    return c.post(f"/api/v1/workspaces/{ws_id}/projects", json={"name": name})


def research_counts(ws_id):
    """Projects, transcripts and highlights in a workspace, to show nothing was deleted."""
    with SessionLocal() as db:
        pids = select(Project.id).where(Project.workspace_id == ws_id)
        return (db.scalar(select(func.count()).select_from(Project).where(Project.workspace_id == ws_id)),
                db.scalar(select(func.count()).select_from(Transcript).where(Transcript.project_id.in_(pids))),
                db.scalar(select(func.count()).select_from(Highlight).where(Highlight.project_id.in_(pids))))


def export_ok(c, ws_id):
    r = c.get(f"/api/v1/workspaces/{ws_id}/export")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return z.namelist()


# --- the whole lifecycle -----------------------------------------------------------------------------

def test_trial_payment_renewal_failure_cancellation_and_expiry(client, hosted, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    st = plan_state(ws["id"])
    assert st.status == "trial" and st.writable and st.plan.key == "trial"
    p = write(client, ws["id"]).json()
    fill(client, p, "lifecycleword")
    counts = research_counts(ws["id"])

    # checkout started; Polar first reports the subscription before the card has gone through
    r = client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": "team"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("https://sandbox.polar.sh/")
    sub = Sub(client, ws["id"], "team")
    sub.send("incomplete")
    assert plan_state(ws["id"]).status == "trial"  # an unpaid checkout doesn't end the trial

    # paid; the first billing period started a few days ago
    sub.start -= timedelta(days=5)
    sub.send("active")
    st = plan_state(ws["id"])
    assert (st.status, st.writable, st.plan.key) == ("active", True, "team")

    # hours used this month, then the plan renews: a new month of hours, the old usage kept on record
    with SessionLocal() as db:
        w = db.get(Workspace, ws["id"])
        usage.record(db, w, None, 3 * 3600)
        db.flush()
        db.execute(TranscriptionUsage.__table__.update().where(TranscriptionUsage.workspace_id == w.id)
                   .values(recorded_at=datetime.now(timezone.utc) - timedelta(days=1)))
        db.commit()
        assert usage.allowance(db, w).used_s == 3 * 3600
    sub.send("active", period_start=datetime.now(timezone.utc) - timedelta(hours=1))  # renewed
    with SessionLocal() as db:
        w = db.get(Workspace, ws["id"])
        assert usage.allowance(db, w).used_s == 0
        assert db.scalar(select(func.count()).select_from(TranscriptionUsage)
                         .where(TranscriptionUsage.workspace_id == w.id)) == 1

    # a failed payment: everything keeps working while Polar retries, with a warning
    sub.send("past_due")
    st = plan_state(ws["id"])
    assert st.status == "past_due" and st.writable and "didn't go through" in st.message
    sub.send("active")
    assert plan_state(ws["id"]).status == "active"

    # cancelled at the end of the period, then the customer changes their mind
    sub.send("active", cancel=True)
    st = plan_state(ws["id"])
    assert st.status == "ending" and st.writable and "nothing is deleted" in st.message
    sub.send("active", cancel=False)
    assert plan_state(ws["id"]).status == "active"

    # cancelled again, and the period ends
    sub.send("active", cancel=True)
    sub.end()
    st = plan_state(ws["id"])
    assert st.status == "lapsed" and not st.writable
    assert write(client, ws["id"]).status_code == 402
    assert client.get(f"/api/v1/workspaces/{ws['id']}/projects").status_code == 200
    assert client.get(f"/api/v1/workspaces/{ws['id']}/search", params={"q": "lifecycleword"}).status_code == 200
    assert any(n.endswith(".json") for n in export_ok(client, ws["id"]))
    assert research_counts(ws["id"]) == counts
    assert client.get(f"/w/{ws['slug']}/billing").status_code == 200  # the owner can pick a plan again

    # a new plan makes it writable again, with everything still there
    again = Sub(client, ws["id"], "starter")
    again.send("active")
    assert plan_state(ws["id"]).status == "active" and write(client, ws["id"], "Back").status_code == 201
    assert research_counts(ws["id"])[1:] == counts[1:]
    again.end()


@pytest.mark.parametrize("status", ["unpaid", "revoked", "incomplete_expired"])
def test_other_ways_a_plan_stops_paying(client, hosted, status):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "starter")
    sub.send("active")
    sub.send(status)
    st = plan_state(ws["id"])
    assert not st.writable and st.status in ("lapsed", "none")
    assert write(client, ws["id"]).status_code == 402
    assert client.get(f"/api/v1/workspaces/{ws['id']}/projects").status_code == 200


def test_an_unpaid_checkout_does_not_replace_a_plan_that_ended(client, hosted):
    ws = new_ws(client)
    old = Sub(client, ws["id"], "team")
    old.send("active")
    old.end()
    assert plan_state(ws["id"]).status == "lapsed"
    new = Sub(client, ws["id"], "team")
    new.send("incomplete")
    st = plan_state(ws["id"])
    assert st.status == "lapsed" and "export" in st.message  # still says what it is, not "no plan yet"
    new.send("active")
    assert plan_state(ws["id"]).status == "active"
    new.end()


# --- downgrades: every scenario from the 17 Dec table ----------------------------------------------------

@pytest.fixture
def private_setup(client, new_client):
    """A workspace with an open and a private project, an editor and a viewer who are not on the private one."""
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "team")
    sub.send("active")
    open_p = write(client, ws["id"], "Open study").json()
    secret = write(client, ws["id"], "Secret study").json()
    fill(client, open_p, "openword")
    t, tag = fill(client, secret, SECRET_WORD)
    ed, vi = new_client(), new_client()
    ed.uid, vi.uid = join(ws["id"], ed.email, "editor"), join(ws["id"], vi.email, "viewer")
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    s = {"ws": ws, "open": open_p, "secret": secret, "t": t, "tag": tag, "ed": ed, "vi": vi, "sub": sub}
    assert not any(sees(ed, s).values()) and not any(sees(vi, s).values())
    yield s
    sub.end()


def test_team_to_starter_keeps_private_projects_private(client, hosted, private_setup):
    s = private_setup
    on_it = s["vi"]
    client.post(f"/p/{s['secret']['id']}/people", data={"user_id": on_it.uid})  # added while on Team
    s["sub"].send("active", plan="starter")
    assert plan_state(s["ws"]["id"]).plan.key == "starter"
    # still hidden from the editor who was never on it, in every listing, search and API; MCP is covered
    # by test_private_projects, which reads the same auth.hidden_project_ids
    assert not any(sees(s["ed"], s).values())
    assert all(sees(on_it, s).values())  # people already on it keep it
    pid = s["secret"]["id"]
    # Starter can't add people to it any more, but access can always be narrowed
    r = client.post(f"/p/{pid}/people", data={"user_id": s["ed"].uid}, follow_redirects=False)
    assert r.status_code in (402, 303) and not any(sees(s["ed"], s).values())
    r = client.post(f"/p/{pid}/people/{on_it.uid}/remove", follow_redirects=False)
    assert r.status_code == 303 and not any(sees(on_it, s).values())
    assert client.post(f"/p/{s['open']['id']}/private", follow_redirects=False).status_code in (402, 303)
    with SessionLocal() as db:
        assert db.get(Project, s["open"]["id"]).private is False


def test_trial_with_private_projects_then_starter(client, hosted, new_client, monkeypatch):
    """His scenario: a Team-level trial, confidential private projects, the trial ends, Starter is bought."""
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    secret = write(client, ws["id"], "Secret study").json()
    t, tag = fill(client, secret, SECRET_WORD)
    ed = new_client()
    ed.uid = join(ws["id"], ed.email, "editor")
    assert client.post(f"/p/{secret['id']}/private", follow_redirects=False).status_code == 303
    s = {"ws": ws, "secret": secret, "t": t, "tag": tag}
    assert not any(sees(ed, s).values())
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 0)  # the trial ends
    assert plan_state(ws["id"]).status == "none"
    assert not any(sees(ed, s).values())
    sub = Sub(client, ws["id"], "starter")
    sub.send("active")
    assert plan_state(ws["id"]).status == "active"
    assert not any(sees(ed, s).values())
    with SessionLocal() as db:
        assert db.get(Project, secret["id"]).private is True
    sub.end()
    assert not any(sees(ed, s).values())  # and after Starter ends too


def test_subscription_expiry_is_read_only_with_export(client, hosted, private_setup):
    s = private_setup
    counts = research_counts(s["ws"]["id"])
    s["sub"].end()
    assert plan_state(s["ws"]["id"]).status == "lapsed"
    names = export_ok(client, s["ws"]["id"])
    assert names  # the owner exports everything, private projects included
    # members read what they could read before, and nothing more
    assert s["ed"].get(f"/api/v1/workspaces/{s['ws']['id']}/projects").status_code == 200
    assert not any(sees(s["ed"], s).values())
    assert s["ed"].post(f"/api/v1/projects/{s['open']['id']}/transcripts",
                        json={"title": "x", "body": "y"}).status_code == 402
    # an owner can still open a private project up or close it to people (narrowing never needs a plan)
    assert client.post(f"/p/{s['secret']['id']}/shared", follow_redirects=False).status_code == 303
    assert research_counts(s["ws"]["id"]) == counts


def test_business_to_team_keeps_the_extra_workspaces(client, hosted):
    first = new_ws(client)
    sub = Sub(client, first["id"], "business")
    sub.send("active")
    extra = []
    for _ in range(2):
        ws = new_ws(client)
        with SessionLocal() as db:
            sub_id = db.get(Workspace, first["id"]).billing_subscription_id
        r = client.post(f"/w/{ws['slug']}/billing/use/{sub_id}", follow_redirects=False)
        assert "Business%20plan" in r.headers["location"]
        extra.append(ws)
    for ws in [first] + extra:
        p = write(client, ws["id"]).json()
        fill(client, p, "businessword")
    counts = {ws["id"]: research_counts(ws["id"]) for ws in [first] + extra}
    assert all(plan_state(ws["id"]).status == "active" for ws in [first] + extra)

    sub.send("active", plan="team")
    assert plan_state(first["id"]).status == "active"
    for ws in extra:
        st = plan_state(ws["id"])
        assert st.status == "over_workspaces" and not st.writable
        assert write(client, ws["id"]).status_code == 402
        assert export_ok(client, ws["id"])
    assert {ws["id"]: research_counts(ws["id"]) for ws in [first] + extra} == counts
    # back to Business: all three work again
    sub.send("active", plan="business")
    assert all(plan_state(ws["id"]).writable for ws in [first] + extra)
    sub.end()


def test_lower_transcription_allowance_keeps_transcripts(client, hosted):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "business")
    sub.send("active")
    p = write(client, ws["id"]).json()
    fill(client, p, "hoursword")
    with SessionLocal() as db:
        usage.record(db, db.get(Workspace, ws["id"]), None, 20 * 3600)  # 20 of 150 hours
        db.commit()
    counts = research_counts(ws["id"])
    sub.send("active", plan="starter")  # 10 hours a month now: already over
    with SessionLocal() as db:
        w = db.get(Workspace, ws["id"])
        a = usage.allowance(db, w)
        assert a.limit_s == 10 * 3600 and a.left_s == 0
        assert usage.upload_problem(db, w) is not None  # no new recordings this month
    assert research_counts(ws["id"]) == counts
    assert client.get(f"/api/v1/projects/{p['id']}/transcripts").json()  # transcripts still there
    assert write(client, ws["id"], "Still writable").status_code == 201  # only transcription is limited
    sub.end()


def test_api_limits_and_permissions_follow_a_plan_change_at_once(client, hosted):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "business")
    sub.send("active")
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.id == main_user_id()))
        assert ratelimit.per_minute(db, owner) == 300
    sub.send("active", plan="starter")
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.id == main_user_id()))
        # no minute-long cache after a change: the next request looks the plan up again
        assert owner.id not in ratelimit._limits
        if not any(plan_state(w).plan and plan_state(w).plan.key == "business" and plan_state(w).writable
                   for w in db.scalars(select(Workspace.id))):
            assert ratelimit.per_minute(db, owner) < 300
    tok = api_token("owner@example.com", scope="write")
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "t"}, headers=h).status_code == 201
    sub.end()
    # the same token: reads work, writes are refused from the very next request
    assert client.get(f"/api/v1/workspaces/{ws['id']}/projects", headers=h).status_code == 200
    assert client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "u"}, headers=h).status_code == 402


# --- emails ---------------------------------------------------------------------------------------------

def test_plan_ended_and_plan_limits_emails(client, hosted, mail_on, new_client):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "team")
    sub.send("active")
    for _ in range(4):
        c = new_client()
        join(ws["id"], c.email, "editor")
    assert not [m for m in mail_on if ws["slug"] in m.body]
    sub.send("active", plan="starter")  # 5 editors on a 3-editor plan
    mine = [m for m in mail_on if ws["slug"] in m.body]
    assert len(mine) == 1 and "needs a choice" in mine[0].subject and "Nothing has been deleted" in mine[0].body
    sub.send("active", plan="starter", cancel=True)
    assert len([m for m in mail_on if ws["slug"] in m.body]) == 1  # cancelling ahead isn't news to them
    sub.end()
    mine = [m for m in mail_on if ws["slug"] in m.body]
    assert len(mine) == 2 and "has ended" in mine[1].subject and "export" in mine[1].body
    sub.end()  # Polar sends it again
    assert len([m for m in mail_on if ws["slug"] in m.body]) == 2

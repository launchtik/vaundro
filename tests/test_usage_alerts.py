"""Transcription hours alerts (master plan step 13, app/billing/notices.py ``hours_alert``).

Owners get one email when a finished transcription takes the plan month's (or the trial's) hours to 80%, and one
when they run out, which offers the plan with more hours. Each goes once per plan month and plan. Hosted only,
and only with email set up.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.billing import notices, usage
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, BillingNotice, TranscriptionUsage, Workspace
from tests.conftest import MAIN_EMAIL
from tests.test_billing import hosted, main_user_id, new_ws, send_webhook, sub_event  # noqa: F401
from tests.test_billing_lifecycle import Sub
from tests.test_email import mail_on  # noqa: F401
from tests.test_plan_features import end_plan
from tests.test_private_projects import join
from tests.test_transcription import _upload
from tests.test_transcription_hours import HOUR, add_usage, empty_queue, planned_project, run_job, sub_row, tx  # noqa: F401


def count(ws_id, seconds):
    """A finished transcription of ``seconds``, counted the way the worker counts it."""
    with SessionLocal() as db:
        usage.record(db, db.get(Workspace, ws_id), None, seconds)
        db.commit()


def alerts(outbox, ws):
    return [m for m in outbox if f"/w/{ws['slug']}/billing" in m.body]


def notice_rows(ws_id):
    with SessionLocal() as db:
        return sorted(db.scalars(select(BillingNotice.kind).where(BillingNotice.workspace_id == ws_id,
                                                                  BillingNotice.kind.like("hours_%"))))


# --- starter: 80%, then used up --------------------------------------------------------------------

def test_starter_warns_at_80_percent_then_offers_team_when_used_up(client, hosted, mail_on, tx):
    ws, proj, sid = planned_project(client, "starter")
    sub = sub_row(sid)
    add_usage(ws["id"], 28800 - 20, sub.id)  # just under 8 of 10 hours

    count(ws["id"], 10)
    assert alerts(mail_on, ws) == []  # still under 80%

    # the worker's own path: a 12-second transcription takes it over 80%
    assert _upload(client, proj["id"]).status_code == 303
    assert run_job().status == "done"
    sent = alerts(mail_on, ws)
    assert len(sent) == 1
    m = sent[0]
    assert m.to == MAIN_EMAIL
    assert m.subject == f"{ws['name']} has used 80% of its transcription hours"
    assert "8 of 10 hours used this month. They reset on" in m.body
    assert "kept, not deleted" in m.body and "Pasting or importing transcripts never uses hours" in m.body

    count(ws["id"], 600)
    assert len(alerts(mail_on, ws)) == 1  # once per month

    add_usage(ws["id"], 36000 - 28800 - 700, sub.id)
    count(ws["id"], 60)  # under a minute left now
    sent = alerts(mail_on, ws)
    assert len(sent) == 2
    m = sent[1]
    assert m.subject == f"{ws['name']} has used all its transcription hours this month"
    assert "used all 10 hours of transcription this month" in m.body
    assert "move to the Team plan under Billing for 40 hours a month" in m.body
    assert "the hours already used this month count toward it" in m.body
    count(ws["id"], 5)
    assert len(alerts(mail_on, ws)) == 2
    assert notice_rows(ws["id"]) == ["hours_80", "hours_used_up"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.workspace_id == ws["id"], AuditEvent.action == "billing.notice_sent")) == 2


def test_jumping_straight_past_the_limit_sends_only_the_used_up_email(client, hosted, mail_on):
    ws, _, sid = planned_project(client, "starter")
    add_usage(ws["id"], 5 * HOUR, sub_row(sid).id)
    count(ws["id"], 6 * HOUR)  # one long recording takes it from 50% to over 100%
    sent = alerts(mail_on, ws)
    assert [m.subject for m in sent] == [f"{ws['name']} has used all its transcription hours this month"]


def test_team_offers_business_and_business_waits_for_the_reset(client, hosted, mail_on, monkeypatch):
    team, _, tsid = planned_project(client, "team")
    add_usage(team["id"], 40 * HOUR - 30, sub_row(tsid).id)
    count(team["id"], 1)
    body = alerts(mail_on, team)[0].body
    assert "used all 40 hours" in body and "move to the Business plan under Billing for 150 hours a month" in body

    biz, _, bsid = planned_project(client, "business")
    try:
        add_usage(biz["id"], 150 * HOUR - 30, sub_row(bsid).id)
        count(biz["id"], 1)
        body = alerts(mail_on, biz)[0].body
        assert "used all 150 hours" in body and "Business is the plan with the most hours" in body
        assert "move to" not in body and "reply to this email" not in body
        # with a reply-to address set, the largest plan can ask for help
        monkeypatch.setattr(get_settings(), "mail_reply_to", "hello@example.com")
        assert "If you need more before then, reply to this email." in notices._upgrade(
            usage.Allowance(150 * HOUR, 150 * HOUR, resets=datetime.now(timezone.utc)), notices.billing.PLANS["business"])
    finally:
        end_plan(client, biz["id"], bsid, "business")


def test_trial_hours(client, hosted, mail_on, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    count(ws["id"], 1.6 * HOUR + 10)
    sent = alerts(mail_on, ws)
    assert len(sent) == 1 and "1.6 of 2 hours used in the free trial." in sent[0].body
    assert "They reset" not in sent[0].body
    count(ws["id"], 0.4 * HOUR)
    m = alerts(mail_on, ws)[1]
    assert m.subject == f"{ws['name']} has used all its transcription hours in the free trial"
    assert "Starter includes 10 hours a month, Team 40 and Business 150" in m.body
    with SessionLocal() as db:
        assert db.scalars(select(BillingNotice.period_key).where(BillingNotice.workspace_id == ws["id"],
                                                                 BillingNotice.kind == "hours_80")).all() == ["trial"]


def test_a_bigger_plan_in_the_same_month_warns_at_its_own_80_percent(client, hosted, mail_on):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "starter")
    sub.send("active")
    sid = sub_row(sub.sid).id
    add_usage(ws["id"], 8.5 * HOUR, sid)
    count(ws["id"], 1)
    assert len(alerts(mail_on, ws)) == 1
    sub.send("active", plan="team")  # same subscription and month, now 40 hours
    count(ws["id"], 1)
    assert len(alerts(mail_on, ws)) == 1  # 8.5 of 40 is nowhere near
    add_usage(ws["id"], 24 * HOUR, sid)
    count(ws["id"], 1)
    sent = alerts(mail_on, ws)
    assert len(sent) == 2 and "32.5 of 40 hours used this month" in sent[1].body


def test_a_new_plan_month_warns_again(client, hosted, mail_on):
    ws = new_ws(client)
    sub = Sub(client, ws["id"], "starter")
    sub.start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=40)  # began 40 days ago
    sub.send("active")
    with SessionLocal() as db:
        start, _ = usage.month_of(sub_row(sub.sid))
    sid = sub_row(sub.sid).id
    # last month: 9 hours, and its warning already went
    add_usage(ws["id"], 9 * HOUR, sid, when=start - timedelta(days=2))
    with SessionLocal() as db:
        db.add(BillingNotice(workspace_id=ws["id"], kind="hours_80",
                             period_key=f"{sid}:starter:{(start - timedelta(days=30)).date().isoformat()}"))
        db.commit()
    count(ws["id"], 1)
    assert alerts(mail_on, ws) == []  # this month starts from nothing
    add_usage(ws["id"], 8 * HOUR, sid)
    count(ws["id"], 1)
    assert len(alerts(mail_on, ws)) == 1


# --- Business: shared hours ------------------------------------------------------------------------

def test_business_tells_every_covered_workspace_once_per_owner(client, hosted, mail_on, new_client):
    ws1, _, sid = planned_project(client, "business")
    ws2 = new_ws(client)
    other_owner = new_client()
    join(ws2["id"], other_owner.email, "owner")
    ev = sub_event(ws2["id"], sid=sid, plan="business", user_id=main_user_id(),
                   modified=datetime.now(timezone.utc) + timedelta(seconds=1))
    assert send_webhook(client, ev).status_code == 202
    try:
        add_usage(ws1["id"], 100 * HOUR, sub_row(sid).id)
        count(ws2["id"], 21 * HOUR)  # 121 of 150, counted in the second workspace
        mine = [m for m in mail_on if m.to == MAIN_EMAIL and "transcription hours" in m.subject]
        theirs = [m for m in mail_on if m.to == other_owner.email and "transcription hours" in m.subject]
        assert len(mine) == 1 and len(theirs) == 1  # the main account owns both workspaces: one email
        assert f"/w/{ws1['slug']}/billing" in mine[0].body
        assert f"/w/{ws2['slug']}/billing" in theirs[0].body
        for m in mine + theirs:
            assert "121 of 150 hours used this month" in m.body
            assert f"shares these hours across its workspaces: {ws1['name']}, {ws2['name']}" in m.body
        assert notice_rows(ws1["id"]) == ["hours_80"] and notice_rows(ws2["id"]) == ["hours_80"]
    finally:
        end_plan(client, ws1["id"], sid, "business")


# --- when there are no alerts ----------------------------------------------------------------------

def test_no_alerts_self_hosted_or_without_email(client, hosted, mail_on, monkeypatch):
    ws, _, sid = planned_project(client, "starter")
    add_usage(ws["id"], 9 * HOUR, sub_row(sid).id)
    monkeypatch.setattr(get_settings(), "mail_backend", "off")
    count(ws["id"], 1)
    assert notice_rows(ws["id"]) == []  # not claimed either, so it goes once email is set up
    monkeypatch.setattr(get_settings(), "mail_backend", "memory")
    monkeypatch.setattr(get_settings(), "hosted", False)
    count(ws["id"], 1)
    assert alerts(mail_on, ws) == [] and notice_rows(ws["id"]) == []


def test_a_failing_alert_never_loses_the_transcript(client, hosted, mail_on, tx, monkeypatch):
    ws, proj, sid = planned_project(client, "starter")
    add_usage(ws["id"], 9 * HOUR, sub_row(sid).id)

    def broken(db, w):
        db.execute(select(1 / 0))  # a database error inside the alert

    monkeypatch.setattr(notices, "hours_alert", broken)
    _upload(client, proj["id"])
    job = run_job()
    assert job.status == "done" and job.transcript_id is not None
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(TranscriptionUsage)
                         .where(TranscriptionUsage.job_id == job.id)) == 1


@pytest.mark.parametrize("used,level", [(0, None), (7.9, None), (8, "hours_80"), (9.9, "hours_80"),
                                        (10 - 59 / 3600, "hours_used_up"), (12, "hours_used_up")])
def test_levels(used, level):
    assert notices._hours_level(usage.Allowance(10 * HOUR, used * HOUR)) == level

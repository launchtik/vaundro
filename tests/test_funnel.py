"""Conversion funnel (master plan step 39): visits and click-throughs from the site, trials, a first interview of the
team's own and a first payment, shown as counts on /ops. Nothing about who did it, and no interview content."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, update

from app import funnel, onboarding, usage
from app.config import get_settings
from app.db import SessionLocal
from app.models import Workspace, WorkspaceOnboarding
from tests.test_account_center import order_event
from tests.test_billing import (  # noqa: F401
    hosted,
    main_user_id,
    new_ws,
    put_on_plan,
    send_webhook,
)
from tests.test_ops import operator, two_factor_on  # noqa: F401

UTC = timezone.utc


def _ws(client, name):
    url = client.post("/workspaces", data={"name": name}, follow_redirects=False).headers["location"]
    return url, url.rsplit("/", 1)[1]


def _progress(slug) -> WorkspaceOnboarding | None:
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == slug))
        return db.get(WorkspaceOnboarding, ws.id)


def _progress_id(ws_id) -> WorkspaceOnboarding | None:
    with SessionLocal() as db:
        return db.get(WorkspaceOnboarding, uuid.UUID(str(ws_id)))


@pytest.fixture
def site_clean():
    with SessionLocal() as db:
        db.execute(text("DELETE FROM usage_counts WHERE event IN ('site_visit', 'trial_cta')"))
        db.commit()


# --- a first interview of their own -----------------------------------------------------------------------------

def test_sample_interviews_are_not_the_teams_own(client):
    ws_url, slug = _ws(client, "Funnel sample")
    client.post(f"{ws_url}/sample-project", follow_redirects=False)
    o = _progress(slug)
    assert o is not None and o.first_transcript_at is not None   # getting-started still sees an interview
    assert o.first_own_transcript_at is None                      # but not one of the team's own
    p_url = client.post(f"{ws_url}/projects", data={"name": "Real study"}, follow_redirects=False).headers["location"]
    client.post(f"{p_url}/transcripts/paste", data={"title": "Call with Ines", "body": "Ines: Invoices take a day."})
    o = _progress(slug)
    assert o.first_own_transcript_at is not None and o.first_own_transcript_at >= o.first_transcript_at


def test_the_sample_flag_ends_with_its_transaction(client):
    """The sample flag holds across the commits inside the block and is gone after it."""
    flag = text("SELECT coalesce(current_setting('vaundro.sample', true), '')")
    with SessionLocal() as db:
        with onboarding.loading_sample(db):
            assert db.scalar(flag) == "on"
            db.commit()
            assert db.scalar(flag) == "on"   # set again in the next transaction inside the block
            db.commit()
        assert db.scalar(flag) != "on"


def test_own_interview_first_keeps_its_time(client):
    ws_url, slug = _ws(client, "Funnel own first")
    p_url = client.post(f"{ws_url}/projects", data={"name": "Study"}, follow_redirects=False).headers["location"]
    client.post(f"{p_url}/transcripts/paste", data={"title": "One", "body": "A: one."})
    first = _progress(slug).first_own_transcript_at
    client.post(f"{p_url}/transcripts/paste", data={"title": "Two", "body": "B: two."})
    client.post(f"{ws_url}/sample-project", follow_redirects=False)
    assert _progress(slug).first_own_transcript_at == first


# --- a first payment ------------------------------------------------------------------------------------------

def test_paid_order_marks_the_workspace_paid(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"])
    assert (_progress_id(ws["id"]) or WorkspaceOnboarding()).first_paid_at is None   # a plan alone isn't a payment
    pending = order_event(sid, status="pending", etype="order.created")
    assert send_webhook(client, pending).status_code == 202
    assert (_progress_id(ws["id"]) or WorkspaceOnboarding()).first_paid_at is None
    free = order_event(sid, amount=0)                                                # a 100% discount
    assert send_webhook(client, free).status_code == 202
    assert (_progress_id(ws["id"]) or WorkspaceOnboarding()).first_paid_at is None
    later = datetime.now(UTC) + timedelta(minutes=1)
    assert send_webhook(client, order_event(sid, oid=pending["data"]["id"], status="paid",
                                            modified=later)).status_code == 202
    paid_at = _progress_id(ws["id"]).first_paid_at
    assert paid_at is not None
    # A refund later doesn't take it back, and a second payment doesn't move it.
    send_webhook(client, order_event(sid, oid=pending["data"]["id"], status="refunded", etype="order.refunded",
                                     modified=later + timedelta(minutes=1)))
    send_webhook(client, order_event(sid, modified=later + timedelta(minutes=2)))
    assert _progress_id(ws["id"]).first_paid_at == paid_at


def test_note_paid_catches_a_workspace_linked_later(client, hosted):  # noqa: F811
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"])
    send_webhook(client, order_event(sid))
    with SessionLocal() as db:   # as if the payment had come before the workspace was linked to the plan
        db.execute(update(WorkspaceOnboarding).where(WorkspaceOnboarding.workspace_id == uuid.UUID(ws["id"]))
                   .values(first_paid_at=None))
        db.commit()
        assert onboarding.note_paid(db) >= 1
        db.commit()
    assert _progress_id(ws["id"]).first_paid_at is not None


# --- counts from the site ------------------------------------------------------------------------------------

def test_hosted_app_takes_site_counts_only(client, hosted, site_clean):  # noqa: F811
    assert not usage.enabled() and usage.site_enabled()
    assert client.post("/e", content="site_visit").status_code == 204
    assert client.post("/e", content="trial_cta", headers={"Origin": "https://vaundro.com"}).status_code == 204
    assert client.post("/e", content="site_visit").status_code == 204
    assert client.post("/e", content="sample_opened").status_code in (204, 400)   # a demo count: not kept
    assert client.post("/e", content="Ines: Invoices take a day.").status_code in (204, 400)
    with SessionLocal() as db:
        rows = dict(db.execute(text("SELECT event, sum(total) FROM usage_counts GROUP BY event")).all())
    assert rows.get("site_visit") == 2 and rows.get("trial_cta") == 1
    assert set(rows) <= set(usage.SITE_EVENTS)
    assert client.get("/usage").status_code == 404   # the launch-counts page stays a demo thing


def test_self_hosted_counts_nothing(client):
    assert not usage.site_enabled()
    assert client.post("/e", content="site_visit").status_code == 404


def test_site_script_sends_to_every_counter():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "site"
    js = (root / "count.js").read_text()
    assert 'meta[name="vaundro-counter"]' in js and "site_visit" in js and "trial_cta" in js
    page = (root / "index.html").read_text()
    assert 'content="https://app.vaundro.com/e"' in page and 'content="https://demo.vaundro.com/e"' in page


# --- the numbers ------------------------------------------------------------------------------------------------

def test_build_counts_each_step(client, hosted, site_clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "operator_emails", "")
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)   # so the new workspaces can add a project
    today = datetime.now(UTC).date()
    with SessionLocal() as db:
        before = funnel.build(db, 7, trial_days=14)
        db.execute(text("INSERT INTO usage_counts (day, event, total, firsts) VALUES "
                        "(:d, 'site_visit', 40, 0), (:d, 'trial_cta', 8, 0), (:old, 'site_visit', 500, 0)"),
                   {"d": today, "old": today - timedelta(days=60)})
        db.commit()
    a_url, a = _ws(client, "Funnel trial A")
    b_url, _ = _ws(client, "Funnel trial B")
    p_url = client.post(f"{a_url}/projects", data={"name": "S"}, follow_redirects=False).headers["location"]
    client.post(f"{p_url}/transcripts/paste", data={"title": "One", "body": "A: one."})
    client.post(f"{b_url}/sample-project", follow_redirects=False)
    with SessionLocal() as db:
        a_id = db.scalar(select(Workspace.id).where(Workspace.slug == a))
    sid = put_on_plan(client, str(a_id))
    send_webhook(client, order_event(sid))
    with SessionLocal() as db:
        f = funnel.build(db, 7, trial_days=14)
    w = f.window
    assert w.label == "Last 7 days" and f.site_counts
    assert w.visits - before.window.visits == 40 and w.clicks - before.window.clicks == 8
    assert w.trials - before.window.trials == 2
    assert w.own_interview - before.window.own_interview == 1
    assert w.paid - before.window.paid == 1
    assert w.in_trial - before.window.in_trial == 2
    assert w.days_to_interview is not None and w.days_to_paid is not None
    assert w.share("visits") is None and w.share("clicks") == round(100 * w.clicks / w.visits)
    # Eight weeks, Monday to Sunday, newest first; the 60-day-old visits are in none of them.
    assert len(f.weeks) == funnel.WEEKS and f.weeks[0].label == "This week"
    assert f.weeks[0].start.weekday() == 0 and f.weeks[1].end == f.weeks[0].start - timedelta(days=1)
    assert sum(s.visits for s in f.weeks) - sum(s.visits for s in before.weeks) == 40
    with SessionLocal() as db:
        assert funnel.build(db, 90, trial_days=14).window.visits - funnel.build(db, 30, trial_days=14).window.visits \
            >= 500


def test_operator_workspaces_are_left_out(client, hosted, monkeypatch):  # noqa: F811
    from tests.conftest import MAIN_EMAIL
    with SessionLocal() as db:
        before = funnel.build(db, 7).window.trials
    _ws(client, "Funnel staff test")
    with SessionLocal() as db:
        assert funnel.build(db, 7).window.trials == before + 1
    monkeypatch.setattr(get_settings(), "operator_emails", MAIN_EMAIL.upper())
    with SessionLocal() as db:   # every one of the main test account's workspaces drops out
        assert funnel.build(db, 7).window.trials < before + 1


def test_trial_end_and_medians():
    created = datetime(2027, 1, 4, 9, tzinfo=UTC)
    o = WorkspaceOnboarding(first_own_transcript_at=created + timedelta(days=2),
                            first_paid_at=created + timedelta(days=13))
    span = funnel._fill(funnel.Span("x", date(2027, 1, 4), date(2027, 1, 10)), {}, [(created, o), (created, None)],
                        now=created + timedelta(days=20), trial_days=14)
    assert (span.trials, span.own_interview, span.paid, span.in_trial) == (2, 1, 1, 0)
    assert span.days_to_interview == 2.0 and span.days_to_paid == 13.0
    assert span.share("own_interview") == 50 and span.share("paid") == 100
    span = funnel._fill(funnel.Span("x", date(2027, 1, 4), date(2027, 1, 10)), {}, [(created, None)],
                        now=created + timedelta(days=3), trial_days=14)
    assert span.in_trial == 1 and span.share("own_interview") == 0 and span.days_to_paid is None


# --- on /ops ----------------------------------------------------------------------------------------------------

def test_ops_shows_the_funnel_without_content(client, operator, hosted, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws_url, slug = _ws(client, "Funnel secret workspace")
    p_url = client.post(f"{ws_url}/projects", data={"name": "Quokka pricing study"},
                        follow_redirects=False).headers["location"]
    client.post(f"{p_url}/transcripts/paste", data={"title": "Call with Zebedee", "body": "Zebedee: we churned."})
    c = operator
    page = c.get("/ops").text
    assert 'id="conversion"' in page and "Last 30 days" in page
    for label in ("Visits to vaundro.com", "Clicked through to the app", "Started a free trial",
                  "Added their own interview", "Paid", "By week", "This week"):
        assert label in page
    assert "Last 7 days" in c.get("/ops?funnel=7").text
    assert "Last 30 days" in c.get("/ops?funnel=12").text   # anything else falls back to 30
    section = page[page.index('id="conversion"'):page.index('id="customers"')]
    for secret in ("Funnel secret workspace", slug, "Quokka", "Zebedee", "churned"):
        assert secret not in section


def test_ops_has_no_funnel_without_billing(operator):  # noqa: F811
    assert 'id="conversion"' not in operator.get("/ops").text

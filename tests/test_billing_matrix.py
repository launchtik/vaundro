"""Billing tests on fake Polar events (master plan step 14).

test_billing.py, test_billing_lifecycle.py and test_billing_downgrade_choices.py cover one plan at a time;
this file runs the same events across every plan and billing interval, the launch-offer count, Business with
five workspaces on a yearly plan, and every downgrade rule of step 12a against a workspace with one of everything
(reports, decision notes, comments, a private project, AI results ...), compared row for row before and after.

Polar is never called: checkouts go to a fake ``polar.send`` and webhooks are signed and posted like Polar's.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import billing
from app.billing import usage
from app.config import get_settings
from app.db import SessionLocal
from app.main import app as asgi_app
from app.models import BillingSubscription, TranscriptionUsage, Workspace
from tests.test_billing import (DISCOUNTS, PRODUCTS, hosted, launch, main_user_id, new_ws, send_webhook,  # noqa: F401
                                sub_event, yearly, yearly_launch)
from tests.test_billing_lifecycle import Sub, export_ok, plan_state, research_counts, write
from tests.test_private_projects import fill
from tests.test_workspace_import import snapshot, source  # noqa: F401

HOUR = 3600.0
PLAN_KEYS = ["starter", "team", "business", "starter_yearly", "team_yearly", "business_yearly"]


def plan_and_interval(product_key):
    plan, _, yearly_ = product_key.partition("_")
    return plan, "year" if yearly_ else "month"


def sub_row(polar_id):
    with SessionLocal() as db:
        return db.scalar(select(BillingSubscription).where(BillingSubscription.polar_subscription_id == polar_id))


def add_usage(ws_id, seconds, sub_id, when):
    with SessionLocal() as db:
        db.add(TranscriptionUsage(workspace_id=ws_id, billing_subscription_id=sub_id, seconds=seconds,
                                  recorded_at=when))
        db.commit()


def allowance(ws_id):
    with SessionLocal() as db:
        return usage.allowance(db, db.get(Workspace, ws_id))


# --- every plan, monthly and yearly, from the trial to the end ----------------------------------------

@pytest.mark.parametrize("product", PLAN_KEYS)
def test_every_plan_and_interval_from_trial_to_expiry(client, yearly, monkeypatch, product):
    plan_key, interval = plan_and_interval(product)
    plan = billing.PLANS[plan_key]
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    ws = new_ws(client)
    st = plan_state(ws["id"])
    assert (st.status, st.writable, st.plan.transcription_hours) == ("trial", True, 2)
    p = write(client, ws["id"]).json()
    fill(client, p, f"matrix{product.replace('_', '')}")
    counts = research_counts(ws["id"])
    with SessionLocal() as db:
        usage.record(db, db.get(Workspace, ws["id"]), None, HOUR)  # an hour used in the trial
        db.commit()

    # the checkout goes to the right Polar product
    r = client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": plan_key, "interval": interval},
                    follow_redirects=False)
    assert r.status_code == 303
    assert yearly[-1][3]["products"] == [PRODUCTS[product]]

    # paid: the plan's limits, price and hours; the trial's hour doesn't count against the plan
    sub = Sub(client, ws["id"], product)
    sub.start -= timedelta(days=40 if interval == "year" else 5)
    sub.send("active")
    row = sub_row(sub.sid)
    assert (row.plan, row.billing_interval, row.founding) == (plan_key, interval, False)
    st = plan_state(ws["id"])
    assert (st.status, st.writable, st.plan.key) == ("active", True, plan_key)
    assert st.plan.max_members == {"starter": 3, "team": None, "business": None}[plan_key]
    assert st.plan.max_workspaces == {"starter": 1, "team": 1, "business": 5}[plan_key]
    a = allowance(ws["id"])
    assert (a.limit_s, a.used_s, a.trial) == (plan.transcription_hours * HOUR, 0, False)
    page = client.get(f"/w/{ws['slug']}/billing").text
    price = f"${plan.yearly_usd:,} a year" if interval == "year" else f"${plan.price_usd} a month"
    assert price in page

    # hours are per month on yearly plans too: this month's use counts, last month's doesn't
    start, resets = usage.month_of(row)
    assert start > datetime.now(timezone.utc) - timedelta(days=32) and resets > datetime.now(timezone.utc)
    add_usage(ws["id"], 3 * HOUR, row.id, datetime.now(timezone.utc) - timedelta(hours=1))
    add_usage(ws["id"], 5 * HOUR, row.id, start - timedelta(days=1))
    assert allowance(ws["id"]).used_s == 3 * HOUR
    if interval == "month":  # renewed: a new period, a new month of hours
        sub.send("active", period_start=datetime.now(timezone.utc) - timedelta(minutes=1))
        assert allowance(ws["id"]).used_s == 0

    # a failed payment keeps everything working; cancelling ahead still works until the end
    sub.send("past_due")
    assert plan_state(ws["id"]).status == "past_due" and write(client, ws["id"], "Still").status_code == 201
    sub.send("active", cancel=True)
    assert plan_state(ws["id"]).status == "ending"

    # the end: read-only with export, nothing deleted, no hours (a recording would wait)
    sub.end()
    st = plan_state(ws["id"])
    assert (st.status, st.writable) == ("lapsed", False)
    assert write(client, ws["id"], "After").status_code == 402
    assert export_ok(client, ws["id"])
    assert research_counts(ws["id"])[1:] == counts[1:]
    assert allowance(ws["id"]) is None
    with SessionLocal() as db:
        assert "read-only" in usage.hold_reason(db, db.get(Workspace, ws["id"]), 60)


# --- the launch offer's count -------------------------------------------------------------------------

def founding_event(ws_id, product):
    ev = sub_event(ws_id, plan=product, user_id=main_user_id())
    ev["data"]["discount_id"] = DISCOUNTS[product]
    return ev


def test_launch_offer_counts_one_place_per_founding_subscription(client, yearly_launch, monkeypatch):
    with SessionLocal() as db:
        taken = billing.founding_count(db)
    monkeypatch.setattr(get_settings(), "launch_offer_limit", taken + len(PLAN_KEYS))
    events = []
    for i, product in enumerate(PLAN_KEYS):
        ws = new_ws(client)
        assert send_webhook(client, ev := founding_event(ws["id"], product)).status_code == 202
        events.append((ws, ev))
        assert send_webhook(client, ev).status_code == 202  # Polar sends it again: still one place
        with SessionLocal() as db:
            assert billing.founding_count(db) == taken + i + 1
        # a full-price subscription takes no place
        other = new_ws(client)
        send_webhook(client, sub_event(other["id"], plan=product, user_id=main_user_id()))
        with SessionLocal() as db:
            assert billing.founding_count(db) == taken + i + 1

    # the limit is reached: no plan, monthly or yearly, gets the offer any more
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "Founding customers" not in page and "for the first year" not in page
    for product in PLAN_KEYS:
        plan_key, interval = plan_and_interval(product)
        client.post(f"/w/{ws['slug']}/billing/checkout", data={"plan": plan_key, "interval": interval},
                    follow_redirects=False)
        assert "discount_id" not in yearly_launch[-1][3]

    # a founding subscription that ends keeps its place (it was given), and its founding mark
    ws0, ev0 = events[0]
    ended = sub_event(ws0["id"], sid=ev0["data"]["id"], plan=PLAN_KEYS[0], status="canceled",
                      user_id=main_user_id(), modified=datetime.now(timezone.utc) + timedelta(seconds=5))
    send_webhook(client, ended)
    with SessionLocal() as db:
        assert billing.founding_count(db) == taken + len(PLAN_KEYS)
        assert not billing.launch_offer_open(db)
    assert sub_row(ev0["data"]["id"]).founding is True
    for ws_, ev in events[1:]:
        send_webhook(client, sub_event(ws_["id"], sid=ev["data"]["id"], plan="starter", status="canceled",
                                       user_id=main_user_id(), modified=datetime.now(timezone.utc) + timedelta(seconds=5)))


def test_launch_offer_with_no_limit_stays_open(client, launch, monkeypatch):
    monkeypatch.setattr(get_settings(), "launch_offer_limit", None)
    ws = new_ws(client)
    send_webhook(client, founding_event(ws["id"], "team"))
    with SessionLocal() as db:
        assert billing.launch_offer_open(db, "starter") and billing.launch_offer_open(db, "business")


# --- Business with five workspaces, yearly ----------------------------------------------------------

def test_business_yearly_five_workspaces_then_team(client, yearly):
    first = new_ws(client)
    sub = Sub(client, first["id"], "business_yearly")
    sub.send("active")
    sid = sub_row(sub.sid).id
    others = [new_ws(client) for _ in range(5)]
    for w in others[:4]:
        r = client.post(f"/w/{w['slug']}/billing/use/{sid}", follow_redirects=False)
        assert "is%20now%20on%20your%20Business%20plan" in r.headers["location"]
    five = [first] + others[:4]
    counts = {}
    for w in five:
        assert plan_state(w["id"]).status == "active"
        p = write(client, w["id"]).json()
        fill(client, p, f"biz{w['slug'].replace('-', '')}")
        counts[w["id"]] = research_counts(w["id"])
    sixth = others[4]
    r = client.post(f"/w/{sixth['slug']}/billing/use/{sid}", follow_redirects=False)
    assert "no%20room" in r.headers["location"]
    assert plan_state(sixth["id"]).status in ("none", "lapsed")

    # one pool of 150 hours a month for all five
    now = datetime.now(timezone.utc)
    for w in five:
        add_usage(w["id"], 20 * HOUR, sid, now)
    for w in five:
        a = allowance(w["id"])
        assert (a.limit_s, a.used_s) == (150 * HOUR, 100 * HOUR)

    # down to Team (yearly): one workspace stays writable, the other four are kept read-only with export
    sub.send("active", plan="team_yearly")
    states = {w["id"]: plan_state(w["id"]) for w in five}
    writable = [w for w in five if states[w["id"]].writable]
    assert len(writable) == 1
    for w in five:
        assert research_counts(w["id"]) == counts[w["id"]]
        assert export_ok(client, w["id"])
        if w not in writable:
            assert states[w["id"]].status == "over_workspaces"
            assert write(client, w["id"], "x").status_code == 402
    # and back up: all five writable again, nothing lost
    sub.send("active", plan="business_yearly")
    for w in five:
        assert plan_state(w["id"]).writable and research_counts(w["id"]) == counts[w["id"]]
    sub.end()


# --- every downgrade rule of step 12a, on a workspace with one of everything -----------------------

CHANGES = [
    ("team", "starter"),                 # Team to Starter: private projects stay as they are
    ("team_yearly", "starter"),          # the same from a yearly plan to a monthly one
    ("business", "team"),                # Business to Team
    ("business", "starter"),             # two steps down at once
    ("business_yearly", "team_yearly"),
    ("team", "team_yearly"),             # monthly to yearly and back are not downgrades, but change the plan
    ("team_yearly", "team"),
    ("starter", "team"),                 # an upgrade
]


def secret_hidden_from(c, s):
    """Ben (a viewer, not on the private project) can't reach it any way we look."""
    ws, secret = s["ws"], s["secret"]
    return (c.get(f"/p/{secret['id']}").status_code == 404
            and "Pilot (private)" not in c.get(f"/api/v1/workspaces/{ws['id']}/projects").text
            and "kept quiet" not in c.get(f"/api/v1/workspaces/{ws['id']}/search", params={"q": "quiet"}).text
            and c.get(f"/api/v1/projects/{secret['id']}/transcripts").status_code == 404)


@pytest.mark.parametrize("before,after", CHANGES)
def test_no_plan_change_deletes_or_exposes_anything(client, yearly, source, before, after):
    ws_id = source["ws"]["id"]
    snap = snapshot(ws_id)
    assert secret_hidden_from(source["ben"], source)

    sub = Sub(client, ws_id, before)
    sub.send("active")
    assert plan_state(ws_id).writable
    sub.send("active", plan=after)
    st = plan_state(ws_id)
    assert st.plan.key == plan_and_interval(after)[0] and st.writable  # owner + 1 editor fit every plan
    assert snapshot(ws_id) == snap
    assert secret_hidden_from(source["ben"], source)

    # however it stops (failed payment, then the end), still nothing deleted or exposed, and export works
    sub.send("past_due")
    assert snapshot(ws_id) == snap
    sub.end()
    assert plan_state(ws_id).status == "lapsed"
    assert snapshot(ws_id) == snap
    assert secret_hidden_from(source["ben"], source)
    assert "manifest.json" in export_ok(client, ws_id)
    # the private project's own people still read it while read-only
    assert source["priya"].get(f"/p/{source['secret']['id']}").status_code == 200


def test_rules_for_features_with_their_own_downgrade_tests():
    """Step 12a also covers custom retention ending: once the plan stops including it nothing is archived or
    deleted (tests/test_retention.py). Shared report links: links stop, the owner is emailed
    (tests/test_report_collab.py)."""
    assert billing.FEATURES["retention"].built
    from tests import test_retention
    assert test_retention.test_nothing_runs_after_the_plan_stops_including_it
    assert billing.FEATURES["report_sharing"].built
    from tests import test_report_collab
    assert test_report_collab.test_hosted_plans_gate_templates_and_sharing

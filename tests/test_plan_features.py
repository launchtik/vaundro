"""Which features and limits each hosted plan includes (app/billing: FEATURES, PLANS, allows/require).

Self-hosted installs (HOSTED off) get every feature; the checks only bite with HOSTED=true.
"""
import itertools

import pytest
from fastapi import APIRouter, Request

from app import billing
from app.api.deps import SessionDep
from app.billing import PlanState
from app.config import get_settings
from app.db import SessionLocal
from app.main import app as fastapi_app
from app.models import Workspace
from app.web import WebUser, _ws
from tests.test_billing import hosted, main_user_id, new_ws, put_on_plan, send_webhook, sub_event  # noqa: F401

def end_plan(client, ws_id, sid, plan):
    """Cancel a test subscription, so the main account has no Business plan with room left for other tests."""
    from datetime import datetime, timedelta, timezone
    ev = sub_event(ws_id, sid=sid, plan=plan, status="canceled", user_id=main_user_id(),
                   modified=datetime.now(timezone.utc) + timedelta(seconds=5))
    assert send_webhook(client, ev).status_code == 202

_n = itertools.count()


def ws_row(ws_id):
    with SessionLocal() as db:
        ws = db.get(Workspace, ws_id)
        db.expunge(ws)
        return ws


# --- the plan table ---------------------------------------------------------------------------------

def test_every_plan_feature_is_known_and_plans_only_add():
    order = sorted(billing.PLANS.values(), key=lambda p: p.price_usd)
    assert [p.key for p in order] == ["starter", "team", "business"]
    for cheaper, dearer in zip(order, order[1:]):
        assert cheaper.features <= dearer.features
        assert cheaper.transcription_hours < dearer.transcription_hours
        assert cheaper.api_per_minute < dearer.api_per_minute
        assert cheaper.support_days > dearer.support_days
    assert all(billing.plans_with(f) for f in billing.FEATURES), "a feature no plan sells"


def test_decided_numbers():
    """The limits decided on 16 Dec 2026 (Plan limits doc). Change them together with the site's pricing table."""
    hours = {k: p.transcription_hours for k, p in billing.PLANS.items()}
    assert hours == {"starter": 10, "team": 40, "business": 150}
    assert {k: p.api_per_minute for k, p in billing.PLANS.items()} == {"starter": 60, "team": 120, "business": 300}
    assert {k: p.support_days for k, p in billing.PLANS.items()} == {"starter": 3, "team": 2, "business": 1}
    assert billing.PLANS["team"].features == {"log_tools", "private_projects", "decision_tracking", "cross_project_ai",
                                              "comments", "evidence_ai",
                                              "version_history", "digest", "workspace_rules", "webhooks",
                                              "tagging_rules", "report_templates", "report_sharing", "collections",
                                              "ai_history", "ai_instructions", "question_templates",
                                              "scheduled_exports", "redaction_terms", "automations", "integrations",
                                              "project_permissions"}
    assert billing.PLANS["starter"].features == frozenset()
    # the trial has Team's features but only 2 transcription hours
    assert billing.TRIAL.features == billing.PLANS["team"].features and billing.TRIAL.transcription_hours == 2


def test_plan_labels():
    assert billing.plans_label("private_projects") == "the Team and Business plans"
    assert billing.plans_label("sso") == "the Business plan"
    assert billing.cheapest_plan_with("log_tools").key == "team"


def test_unknown_feature_is_a_bug():
    with pytest.raises(KeyError):
        PlanState.unlimited().allows("teleport")


# --- self-hosted: everything ------------------------------------------------------------------------

def test_self_hosted_allows_every_feature(client):
    assert not billing.enabled()
    ws = ws_row(new_ws(client)["id"])
    with SessionLocal() as db:
        for f in billing.FEATURES:
            assert billing.allows(db, ws, f)
            assert billing.feature_problem(db, ws, f) is None
            billing.require(db, ws, f)  # no exception
    assert all(PlanState.unlimited().allows(f) for f in billing.FEATURES)


def test_demo_allows_every_feature(client, hosted, monkeypatch):
    ws = ws_row(new_ws(client)["id"])
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    with SessionLocal() as db:
        assert all(billing.allows(db, ws, f) for f in billing.FEATURES)


# --- hosted: by plan --------------------------------------------------------------------------------

@pytest.mark.parametrize("plan,has,lacks", [
    ("starter", [], ["log_tools", "private_projects", "sso"]),
    ("team", ["log_tools", "private_projects"], ["sso", "org_admin", "retention"]),
    ("business", list(billing.BUSINESS_FEATURES), []),
])
def test_features_follow_the_plan(client, hosted, plan, has, lacks):
    ws = new_ws(client)
    sid = put_on_plan(client, ws["id"], plan=plan)
    row = ws_row(ws["id"])
    with SessionLocal() as db:
        for f in has:
            assert billing.allows(db, row, f), f
        for f in lacks:
            assert not billing.allows(db, row, f), f
            with pytest.raises(billing.FeatureLocked) as e:
                billing.require(db, row, f)
            assert e.value.feature == f and "under Billing" in e.value.message
    end_plan(client, ws["id"], sid, plan)


def test_messages_name_the_plans(client, hosted):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    row = ws_row(ws["id"])
    with SessionLocal() as db:
        assert billing.feature_problem(db, row, "private_projects") == (
            "Private projects are on the Team and Business plans. A workspace owner can change the plan under Billing.")
        assert billing.feature_problem(db, row, "sso").startswith("Single sign-on and SCIM is on the Business plan.")


def test_trial_has_team_features(client, hosted, monkeypatch):
    monkeypatch.setattr(get_settings(), "hosted_trial_days", 14)
    row = ws_row(new_ws(client)["id"])
    with SessionLocal() as db:
        st = billing.state(db, row)
        assert st.status == "trial" and st.plan.transcription_hours == 2
        assert billing.allows(db, row, "private_projects", st) and not billing.allows(db, row, "sso", st)


def test_no_plan_or_ended_plan_includes_nothing(client, hosted):
    row = ws_row(new_ws(client)["id"])  # hosted_trial_days is 0 in the fixture: no plan at all
    with SessionLocal() as db:
        assert not any(billing.allows(db, row, f) for f in billing.FEATURES)
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="business", status="canceled")
    row = ws_row(ws["id"])
    with SessionLocal() as db:
        st = billing.state(db, row)
        assert st.status == "lapsed" and st.plan.key == "business"
        assert not any(billing.allows(db, row, f, st) for f in billing.FEATURES)


def test_failed_payment_keeps_features(client, hosted):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="team", status="past_due")
    row = ws_row(ws["id"])
    with SessionLocal() as db:
        assert billing.allows(db, row, "private_projects")


# --- how a refused feature looks --------------------------------------------------------------------

router = APIRouter()


@router.get("/api/v1/_test/feature/{ws_id}")
def _api_probe(ws_id: str, db=SessionDep):
    import uuid
    billing.require(db, db.get(Workspace, uuid.UUID(ws_id)), "private_projects")
    return {"ok": True}


@router.get("/w/{slug}/_test/feature")
def _web_probe(slug: str, request: Request, user=WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "viewer")
    billing.require(db, ws, "private_projects", getattr(request.state, "plan_state", None))
    return {"ok": True}


@router.post("/w/{slug}/_test/feature")
def _web_probe_post(slug: str, request: Request, user=WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "viewer")
    billing.require(db, ws, "private_projects")
    return {"ok": True}


@pytest.fixture
def probes(client):
    before = list(fastapi_app.router.routes)
    fastapi_app.include_router(router)
    yield
    fastapi_app.router.routes[:] = before


def test_refused_feature_responses(client, hosted, probes):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="starter")
    r = client.get(f"/api/v1/_test/feature/{ws['id']}")
    assert r.status_code == 402
    assert r.json() == {"detail": "Private projects are on the Team and Business plans. A workspace owner can "
                                  "change the plan under Billing.", "feature": "private_projects",
                        "plans": ["team", "business"]}
    page = client.get(f"/w/{ws['slug']}/_test/feature")
    assert page.status_code == 402 and "Not on this workspace" in page.text
    assert f'href="/w/{ws["slug"]}/billing"' in page.text  # the owner gets a link to the plans
    r = client.post(f"/w/{ws['slug']}/_test/feature", follow_redirects=False,
                    headers={"referer": f"http://testserver/w/{ws['slug']}"})
    assert r.status_code == 303 and "Not%20saved" in r.headers["location"]


def test_allowed_feature_passes(client, hosted, probes):
    ws = new_ws(client)
    put_on_plan(client, ws["id"], plan="team")
    assert client.get(f"/api/v1/_test/feature/{ws['id']}").json() == {"ok": True}


def test_self_hosted_probe_passes(client, probes):
    ws = new_ws(client)
    assert client.get(f"/api/v1/_test/feature/{ws['id']}").json() == {"ok": True}


# --- billing page and the template note -------------------------------------------------------------

def test_billing_page_shows_transcription_hours(client, hosted):
    ws = new_ws(client)
    page = client.get(f"/w/{ws['slug']}/billing").text
    assert "10 hours a month" in page and "40 hours a month" in page and "150 hours a month, shared" in page
    # built features are listed on the plans; ones that aren't built yet are not
    assert "Private projects" in page and "Single sign-on" not in page
    sid = put_on_plan(client, ws["id"], plan="business")
    assert "150 hours a month, shared by the plan" in client.get(f"/w/{ws['slug']}/billing").text
    end_plan(client, ws["id"], sid, "business")


def test_plan_note_macro(client):
    from app.web import templates
    t = templates.env.from_string('{% from "_plan_note.html" import plan_note %}[{{ plan_note(st, "sso") }}]')
    assert t.render(st=None) == "[]"
    assert t.render(st=PlanState.unlimited()) == "[]"
    starter = PlanState("active", True, billing.PLANS["starter"])
    assert t.render(st=starter) == '[<span class="badge plan-note">Business plan</span>]'
    assert t.render(st=PlanState("active", True, billing.PLANS["business"])) == "[]"

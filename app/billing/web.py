"""Billing pages for workspace owners, and Polar's webhook. Every route here is 404 unless HOSTED=true."""
import uuid

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, auth, billing
from app.api.deps import SessionDep
from app.billing import notices, polar
from app.db import SessionLocal
from app.models import BillingSubscription, User, Workspace
from app.billing import usage
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter()
WEBHOOK_PATH = "/billing/polar/webhook"


def _enabled() -> None:
    if not billing.enabled():
        raise HTTPException(404, "not found")


def _billing_ws(request: Request, db: Session, slug: str) -> Workspace:
    _enabled()
    return _ws(request, db, slug, "owner")


@router.get("/w/{slug}/billing", response_class=HTMLResponse)
def billing_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    st = request.state.plan_state
    sub = st.subscription
    covered = linked = would_drop = None
    if sub is not None:
        linked = db.scalar(select(func.count()).select_from(Workspace)
                           .where(Workspace.billing_subscription_id == sub.id)) or 0
        covered_ids = billing.covered_workspace_ids(db, sub)
        covered = len(covered_ids)
        if st.status == "over_workspaces" and covered_ids:
            # Choosing this workspace moves the plan off the last one it covers now.
            would_drop = db.get(Workspace, covered_ids[-1])
    # A Business plan this owner already pays for, with room for this workspace too.
    room = [] if billing.subscription_pays(sub) and st.status != "over_workspaces" else [
        s for s in billing.subscriptions_with_room(db, user.id) if s.id != ws.billing_subscription_id]
    return _render(request, "billing.html", ws=ws, st=st, sub=sub, plans=list(billing.PLANS.values()), plans_by_key=billing.PLANS,
                   free_viewers=billing.FREE_VIEWERS, built_features=billing.built_features,
                   hours=usage.allowance(db, ws, st),
                   linked=linked, covered=covered, room=room, would_drop=would_drop, ready=billing.configured(),
                   yearly=billing.yearly_ready(), launch_keys=set(billing.launch_discounts("month")) if billing.launch_offer_open(db) else set(),
                   launch_keys_yearly=set(billing.launch_discounts("year")) if billing.launch_offer_open(db, interval="year") else set(),
                   launch_months=billing.LAUNCH_MONTHS,
                   pays_here=sub is not None and sub.user_id == user.id)


@router.post("/w/{slug}/billing/checkout")
def billing_checkout(slug: str, request: Request, plan: str = Form(""), interval: str = Form("month"),
                     user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    if plan not in billing.PLANS or interval not in billing.INTERVALS:
        return _redirect(f"/w/{slug}/billing", "Pick one of the plans.")
    if not billing.configured() or (interval == "year" and not billing.yearly_ready()):
        return _redirect(f"/w/{slug}/billing", "Payments aren't set up on this server yet.")
    if billing.subscription_pays(request.state.plan_state.subscription) and request.state.plan_state.status != "over_workspaces":
        return _redirect(f"/w/{slug}/billing", "This workspace already has a plan. Change it with Manage billing.")
    base = auth.base_url(request)
    try:
        url = polar.create_checkout(plan, ws, user, success_url=f"{base}/w/{ws.slug}/billing?paid=1",
                                    return_url=f"{base}/w/{ws.slug}/billing", interval=interval,
                                    launch_offer=billing.launch_offer_open(db, plan, interval))
    except polar.PolarError:
        return _redirect(f"/w/{slug}/billing", "Couldn't start the checkout. Nothing was charged; try again in a minute.")
    audit.record(db, "billing.checkout_started", request=request, actor=user, workspace_id=ws.id,
                 target=billing.PLANS[plan].name, interval=interval)
    db.commit()
    return _redirect(url)


@router.post("/w/{slug}/billing/portal")
def billing_portal(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    sub = request.state.plan_state.subscription
    if sub is None:
        return _redirect(f"/w/{slug}/billing", "This workspace has no plan to manage yet.")
    if sub.user_id != user.id:
        # Polar's portal shows the payer's card and invoices, so only the payer can open it.
        return _redirect(f"/w/{slug}/billing", "Only the person who pays for this plan can manage it.")
    try:
        url = polar.portal_url(sub)
    except polar.PolarError:
        return _redirect(f"/w/{slug}/billing", "Couldn't open billing at Polar. Try again in a minute.")
    return _redirect(url)


@router.post("/w/{slug}/billing/use/{sub_id}")
def billing_use(slug: str, sub_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Put this workspace on a Business plan the owner already pays for (up to five workspaces)."""
    ws = _billing_ws(request, db, slug)
    sub = db.get(BillingSubscription, sub_id)
    if sub is None or sub.user_id != user.id:
        raise HTTPException(404, "plan not found")
    if sub not in billing.subscriptions_with_room(db, user.id):
        return _redirect(f"/w/{slug}/billing", "That plan has no room for another workspace.")
    current = request.state.plan_state.subscription
    if billing.subscription_pays(current) and request.state.plan_state.status != "over_workspaces":
        return _redirect(f"/w/{slug}/billing", "This workspace already has a plan.")
    ws.billing_subscription_id = sub.id
    audit.record(db, "billing.workspace_added", request=request, actor=user, workspace_id=ws.id,
                 target=billing.PLANS[sub.plan].name)
    billing.record_role_changes(db, ws, billing.restore_paused(db, ws), paused=False, request=request, actor=user)
    db.commit()
    return _redirect(f"/w/{slug}/billing", f"{ws.name} is now on your {billing.PLANS[sub.plan].name} plan.")


@router.get("/w/{slug}/billing/editors", response_class=HTMLResponse)
def billing_editors(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """After a move to a plan with fewer editors: an owner picks who stays active."""
    ws = _billing_ws(request, db, slug)
    st = request.state.plan_state
    if st.status != "over_members":
        return _redirect(f"/w/{slug}/billing", "This workspace's plan has room for everyone.")
    return _render(request, "billing_editors.html", ws=ws, st=st, editors=billing.editors(db, ws),
                   required=billing.must_stay_active(db, ws, user))


@router.post("/w/{slug}/billing/editors")
def billing_editors_save(slug: str, request: Request, keep: Annotated[list[str], Form()] = [],
                         user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    auth.lock_workspace(db, ws.id)  # two owners choosing at once must not pause each other
    chosen = set()
    for k in keep:
        try:
            chosen.add(uuid.UUID(k))
        except ValueError:
            return _redirect(f"/w/{slug}/billing/editors", "Pick from the workspace's current owners and editors.")
    chosen |= billing.must_stay_active(db, ws, user)  # shown ticked and fixed on the page
    if problem := billing.active_choice_problem(db, ws, user, chosen):
        dest = "editors" if billing.state(db, ws).status == "over_members" else ""
        return _redirect(f"/w/{slug}/billing/{dest}".rstrip("/"), problem)
    paused = billing.pause_others(db, ws, chosen)
    billing.record_role_changes(db, ws, paused, paused=True, request=request, actor=user)
    db.commit()
    n = len(paused)
    return _redirect(f"/w/{slug}/billing", (
        f"{n} {'person is a viewer' if n == 1 else 'people are viewers'} for now and can still read everything "
        "they could before. They get their role back when the plan has room."))


@router.post("/w/{slug}/billing/cover")
def billing_cover(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """After a move to a plan that covers fewer workspaces: the payer makes this one of the covered ones."""
    ws = _billing_ws(request, db, slug)
    st = request.state.plan_state
    sub = st.subscription
    if st.status != "over_workspaces" or sub is None:
        return _redirect(f"/w/{slug}/billing", "The plan already covers this workspace.")
    if sub.user_id != user.id:
        return _redirect(f"/w/{slug}/billing", "Only the person who pays for this plan can choose which workspaces it covers.")
    dropped = billing.choose_covered(db, ws)
    plan = billing.PLANS[sub.plan].name
    audit.record(db, "billing.workspace_chosen", request=request, actor=user, workspace_id=ws.id, target=plan)
    for other in dropped:
        audit.record(db, "billing.workspace_uncovered", request=request, actor=user, workspace_id=other.id,
                     target=ws.name, plan=plan)
        notices.coverage_moved(db, sub, other, ws)
    billing.record_role_changes(db, ws, billing.restore_paused(db, ws), paused=False, request=request, actor=user)
    db.commit()
    names = ", ".join(o.name for o in dropped)
    return _redirect(f"/w/{slug}/billing", f"Your {plan} plan now covers {ws.name}." + (
        f" {names} {'is' if len(dropped) == 1 else 'are'} read-only now, with nothing deleted, and the owners "
        "were emailed." if dropped else ""))


@router.post(WEBHOOK_PATH)
async def polar_webhook(request: Request):
    """Polar's webhook endpoint. Answers within Polar's 10 seconds; anything not from Polar gets 400."""
    _enabled()
    body = await request.body()
    with SessionLocal() as db:
        try:
            outcome = polar.handle_webhook(db, body, request.headers)
        except polar.WebhookError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
        except IntegrityError:  # the same delivery arrived twice at once
            db.rollback()
            outcome = "duplicate"
    return JSONResponse({"ok": True, "outcome": outcome}, status_code=202)

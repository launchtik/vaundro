"""Billing pages for workspace owners, and Polar's webhook. Every route here is 404 unless HOSTED=true."""
import threading
import uuid
from urllib.parse import urlencode

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import audit, auth, billing
from app.api.deps import SessionDep
from app.billing import notices, plan_change, polar
from app.config import get_settings
from app.db import SessionLocal
from app.models import BillingOrder, BillingSubscription, BillingWebhookEvent, User, Workspace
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
    # Each plan card lists only what it adds to the plan before it ("Everything in Team", then the new ones).
    adds, before, prev = {}, {}, None
    for p in billing.PLANS.values():
        have = billing.built_features(p)
        adds[p.key] = [f for f in have if prev is None or f.key not in prev[1]]
        before[p.key] = prev[0].name if prev else None
        prev = (p, {f.key for f in have})
    return _render(request, "billing.html", ws=ws, st=st, sub=sub, plans=list(billing.PLANS.values()), plans_by_key=billing.PLANS,
                   plan_adds=adds, plan_before=before,
                   free_viewers=billing.FREE_VIEWERS, built_features=billing.built_features,
                   hours=usage.allowance(db, ws, st),
                   linked=linked, covered=covered, room=room, would_drop=would_drop, ready=billing.configured(),
                   yearly=billing.yearly_ready(), launch_keys=set(billing.launch_discounts("month")) if billing.launch_offer_open(db) else set(),
                   launch_keys_yearly=set(billing.launch_discounts("year")) if billing.launch_offer_open(db, interval="year") else set(),
                   launch_months=billing.LAUNCH_MONTHS, contact_only=billing.contact_only,
                   sales_email=get_settings().sales_email,
                   pays_here=sub is not None and sub.user_id == user.id,
                   orders=payments(db, sub) if sub is not None and sub.user_id == user.id else [],
                   polar_price=polar_price(sub),
                   money=money, order_reasons=ORDER_REASONS, order_statuses=ORDER_STATUSES)


def polar_price(sub: BillingSubscription | None, now=None) -> str | None:
    """What Polar charges for ``sub`` each period, as "$79 a month", when it differs from the price worked out
    from the plan (the launch price for a founding customer's first months, else the list price). None when they
    agree or Polar hasn't said. They differ when a founding customer changed plan or interval in Polar's portal:
    Polar keeps the first plan's launch discount, a fixed amount off, on the new plan."""
    if sub is None or sub.amount is None:
        return None
    plan = billing.PLANS.get(sub.plan)
    if plan is None or not plan.price_usd:
        return None
    from app import ops
    launch = ops.launch_price_applies(sub, now or billing.now())
    year = sub.billing_interval == "year"
    if year:
        expected = plan.launch_yearly_usd if launch else plan.yearly_usd
    else:
        expected = plan.launch_usd if launch else plan.price_usd
    if sub.amount == expected * 100 and (sub.currency or "usd") == "usd":
        return None
    return f"{money(sub.amount, sub.currency or 'usd')} a {'year' if year else 'month'}"


ORDER_REASONS = {"subscription_create": "First payment", "subscription_cycle": "Renewal",
                 "subscription_update": "Plan change", "purchase": "Purchase"}
ORDER_STATUSES = {"paid": "Paid", "pending": "Pending", "refunded": "Refunded",
                  "partially_refunded": "Partly refunded"}


def money(cents: int, currency: str) -> str:
    """$29.00 for US dollars, 29.00 EUR for anything else; a credit (a negative order) as -$261.00."""
    sign = "-" if (cents or 0) < 0 else ""
    amount = f"{abs(cents or 0) / 100:,.2f}"
    return f"{sign}${amount}" if (currency or "usd").lower() == "usd" else f"{sign}{amount} {currency.upper()}"


def payments(db: Session, sub: BillingSubscription, limit: int = 24) -> list[BillingOrder]:
    """The plan's payments, newest first (Polar's orders, from its webhooks). Shown to the payer only."""
    return list(db.scalars(select(BillingOrder).where(BillingOrder.billing_subscription_id == sub.id)
                           .order_by(BillingOrder.ordered_at.desc().nullslast(), BillingOrder.created_at.desc())
                           .limit(limit)))


def _payer_sub(request: Request, slug: str, user: User) -> BillingSubscription | str:
    """The subscription this owner pays for here, or why they can't act on it."""
    st = request.state.plan_state
    sub = st.subscription
    if sub is None or st.status in ("lapsed", "none"):
        return "This workspace has no plan to cancel."
    if sub.user_id != user.id:
        return "Only the person who pays for this plan can cancel it."
    return sub


@router.get("/w/{slug}/billing/cancel", response_class=HTMLResponse)
def billing_cancel_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    sub = _payer_sub(request, slug, user)
    if isinstance(sub, str):
        return _redirect(f"/w/{slug}/billing", sub)
    if sub.cancel_at_period_end:
        return _redirect(f"/w/{slug}/billing", "This plan is already cancelled. You can undo that on this page.")
    covered = db.scalars(select(Workspace).where(Workspace.id.in_(billing.covered_workspace_ids(db, sub)))
                         .order_by(Workspace.name)).all()
    return _render(request, "billing_cancel.html", ws=ws, st=request.state.plan_state, sub=sub,
                   covered=covered, reasons=polar.CANCEL_REASONS)


@router.post("/w/{slug}/billing/cancel")
def billing_cancel(slug: str, request: Request, reason: str = Form(""), comment: str = Form(""),
                   user: User = WebUser, db: Session = SessionDep):
    """Cancel at the end of the paid period (never at once), through Polar's API."""
    ws = _billing_ws(request, db, slug)
    sub = _payer_sub(request, slug, user)
    if isinstance(sub, str):
        return _redirect(f"/w/{slug}/billing", sub)
    if sub.cancel_at_period_end:
        return _redirect(f"/w/{slug}/billing", "This plan is already cancelled.")
    try:
        polar.set_cancel(db, sub, True, reason or None, comment or None)
    except polar.PolarError:
        db.rollback()
        return _redirect(f"/w/{slug}/billing/cancel", "Couldn't reach Polar, so nothing changed. Try again in a "
                                                      "minute, or cancel under Manage billing.")
    audit.record(db, "billing.cancelled", request=request, actor=user, workspace_id=ws.id,
                 target=billing.PLANS[sub.plan].name, reason=reason if reason in polar.CANCEL_REASONS else None)
    db.commit()
    end = billing._date(sub.current_period_end) if sub.current_period_end else "the end of the paid period"
    return _redirect(f"/w/{slug}/billing", f"Cancelled. The {billing.PLANS[sub.plan].name} plan keeps working until "
                                           f"{end}, and you won't be charged again. You can undo this until then.")


@router.post("/w/{slug}/billing/resume")
def billing_resume(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Undo a cancel before the period ends: the plan renews as before."""
    ws = _billing_ws(request, db, slug)
    sub = _payer_sub(request, slug, user)
    if isinstance(sub, str):
        return _redirect(f"/w/{slug}/billing", sub.replace("cancel it", "change it"))
    if not sub.cancel_at_period_end or request.state.plan_state.status not in ("ending", "active", "past_due"):
        return _redirect(f"/w/{slug}/billing", "This plan isn't cancelled.")
    try:
        polar.set_cancel(db, sub, False)
    except polar.PolarError:
        db.rollback()
        return _redirect(f"/w/{slug}/billing", "Couldn't reach Polar, so the plan is still cancelled. Try again in a "
                                               "minute, or use Manage billing.")
    audit.record(db, "billing.cancel_undone", request=request, actor=user, workspace_id=ws.id,
                 target=billing.PLANS[sub.plan].name)
    db.commit()
    when = f" on {billing._date(sub.current_period_end)}" if sub.current_period_end else ""
    return _redirect(f"/w/{slug}/billing", f"The {billing.PLANS[sub.plan].name} plan will renew{when} as before.")


@router.get("/w/{slug}/billing/plan", response_class=HTMLResponse)
def billing_plan_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Change plan or billing interval, with what each choice means for the workspace (account center)."""
    ws = _billing_ws(request, db, slug)
    st = request.state.plan_state
    sub = st.subscription
    if why := plan_change.problem(sub, user.id):
        return _redirect(f"/w/{slug}/billing", why)
    from app import ops
    return _render(request, "billing_plan.html", ws=ws, st=st, sub=sub, current=billing.PLANS[sub.plan],
                   options=plan_change.options(db, ws, sub), polar_price=polar_price(sub),
                   founding=ops.launch_price_applies(sub, billing.now()))


@router.post("/w/{slug}/billing/plan")
def billing_plan_change(slug: str, request: Request, plan: str = Form(""), interval: str = Form("month"),
                        user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    sub = request.state.plan_state.subscription
    if why := plan_change.problem(sub, user.id):
        return _redirect(f"/w/{slug}/billing", why)
    choice = plan_change.find(db, ws, sub, plan, interval)
    if choice is None:
        return _redirect(f"/w/{slug}/billing/plan", "Pick one of the plans on this page.")
    before = billing.PLANS[sub.plan].name
    try:
        out = polar.change_plan(db, sub, plan, interval)
    except polar.PolarError:
        db.rollback()
        return _redirect(f"/w/{slug}/billing/plan", "Polar didn't make the change, so the plan is as it was. If a "
                                                    "payment was declined, update the card with Manage billing "
                                                    "and try again.")
    audit.record(db, "billing.plan_changed", request=request, actor=user, workspace_id=ws.id,
                 target=choice.plan.name, interval=interval, before=before)
    db.commit()
    if out is None:
        return _redirect(f"/w/{slug}/billing", f"Polar is moving the plan to {choice.label}. This page shows it "
                                               "once Polar confirms, usually within a minute.")
    # Same as after a change in Polar's portal: a founding customer keeps the launch price of the new plan.
    polar.match_launch_discount(db, out)
    return _redirect(f"/w/{slug}/billing", f"The plan is now {choice.label}. Polar settles the difference for the "
                                           "rest of this period, and the payment shows under Payments.")


@router.get("/w/{slug}/billing/invoice/{order_id}")
def billing_invoice(slug: str, order_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Send the payer to the PDF invoice for one payment (a short-lived link from Polar)."""
    _billing_ws(request, db, slug)
    sub = request.state.plan_state.subscription
    order = db.get(BillingOrder, order_id)
    # Invoices carry the payer's billing name and address, so only the payer gets them.
    if sub is None or sub.user_id != user.id or order is None or order.billing_subscription_id != sub.id:
        raise HTTPException(404, "payment not found")
    if order.status not in ("paid", "refunded", "partially_refunded"):
        return _redirect(f"/w/{slug}/billing#payments", "This payment hasn't gone through, so it has no invoice.")
    try:
        url = polar.invoice_url(db, order)
    except polar.InvoiceNotReady as e:
        db.commit()
        return _redirect(f"/w/{slug}/billing#payments", str(e))
    except polar.PolarError:
        db.rollback()
        return _redirect(f"/w/{slug}/billing#payments", "Couldn't get the invoice from Polar. Try again in a minute, "
                                                        "or download it under Manage billing.")
    db.commit()
    return _redirect(url)


@router.post("/w/{slug}/billing/checkout")
def billing_checkout(slug: str, request: Request, plan: str = Form(""), interval: str = Form("month"),
                     user: User = WebUser, db: Session = SessionDep):
    ws = _billing_ws(request, db, slug)
    if plan not in billing.PLANS or interval not in billing.INTERVALS:
        return _redirect(f"/w/{slug}/billing", "Pick one of the plans.")
    if not billing.configured() or (interval == "year" and not billing.yearly_ready()):
        return _redirect(f"/w/{slug}/billing", "Payments aren't set up on this server yet.")
    if billing.contact_only(plan):
        return _redirect(f"/w/{slug}/billing", f"{billing.PLANS[plan].name} is set up with us directly. Write to "
                         f"{get_settings().sales_email} and we'll get your workspaces ready.")
    if billing.subscription_pays(request.state.plan_state.subscription) and request.state.plan_state.status != "over_workspaces":
        return _redirect(f"/w/{slug}/billing", "This workspace already has a plan. Change it with Change plan on this page.")
    base = auth.base_url(request)
    try:
        url = polar.create_checkout(plan, ws, user, success_url=f"{base}/w/{ws.slug}/billing/welcome?checkout_id={{CHECKOUT_ID}}",
                                    return_url=f"{base}/w/{ws.slug}/billing", interval=interval,
                                    launch_offer=billing.launch_offer_open(db, plan, interval))
    except polar.PolarError:
        return _redirect(f"/w/{slug}/billing", "Couldn't start the checkout. Nothing was charged; try again in a minute.")
    audit.record(db, "billing.checkout_started", request=request, actor=user, workspace_id=ws.id,
                 target=billing.PLANS[plan].name, interval=interval)
    db.commit()
    return _redirect(url)


WELCOME_REFRESH_SECONDS = 3
WELCOME_TRIES = 20  # about a minute of "confirming" before the page stops reloading and says so


@router.get("/w/{slug}/billing/welcome", response_class=HTMLResponse)
def billing_welcome(slug: str, request: Request, checkout_id: str = "", n: int = 0,
                    user: User = WebUser, db: Session = SessionDep):
    """Where Polar sends the owner after paying. Polar's webhook can come a few seconds after them, so until the
    plan shows here the page says it is confirming and reloads itself, and it says so plainly if the checkout failed."""
    ws = _billing_ws(request, db, slug)
    st = request.state.plan_state
    sub = st.subscription
    if st.status in ("active", "ending", "over_members", "past_due"):
        state = "done"
    else:
        status = None
        if checkout_id:
            try:
                status = polar.checkout_status(checkout_id, ws)
            except polar.PolarError:
                pass  # can't ask Polar now: keep waiting for the webhook
        if status in ("failed", "expired"):
            state = "failed"
        elif status == "open":
            state = "unpaid"
        else:
            state = "slow" if n >= WELCOME_TRIES else "pending"
    return _render(request, "billing_welcome.html", ws=ws, st=st, sub=sub, state=state,
                   pays_here=sub is not None and sub.user_id == user.id, polar_price=polar_price(sub), launch_months=billing.LAUNCH_MONTHS,
                   refresh=f"/w/{ws.slug}/billing/welcome?{urlencode({'checkout_id': checkout_id, 'n': n + 1})}"
                   if state == "pending" else None, refresh_seconds=WELCOME_REFRESH_SECONDS,
                   sales_email=get_settings().sales_email)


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
    db.flush()
    from app import onboarding
    onboarding.note_paid(db)  # a workspace that joins a plan already paid for counts as converted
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
        from app import report_shares  # links to its reports stop with its plan
        report_shares.sweep(db, other)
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
    try:  # in a worker thread: it may call Polar, which would otherwise stop every other request meanwhile
        outcome = await run_in_threadpool(_handle_webhook, body, request.headers)
    except polar.WebhookError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    return JSONResponse({"ok": True, "outcome": outcome}, status_code=202)


_webhook_lock = threading.Lock()  # one event at a time, as before: two events for one new subscription mustn't race


def _handle_webhook(body: bytes, headers) -> str:
    with _webhook_lock, SessionLocal() as db:
        try:
            return polar.handle_webhook(db, body, headers)
        except IntegrityError:
            db.rollback()
            if db.get(BillingWebhookEvent, headers.get("webhook-id")) is not None:  # the same delivery, twice at once
                return "duplicate"
            raise  # any other conflict: answer an error so Polar sends the event again

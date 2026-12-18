"""Changing plan inside Vaundro (account center, master plan step 36): ``/w/{slug}/billing/plan``.

Polar's portal can change the plan too, but it can't say what a smaller plan means for the workspace. This page
shows, for each plan and billing interval, what the payer would pay and what changes: editors over the limit,
workspaces the plan stops covering, plan features that stop taking new changes, shared report links that stop,
hours already used this month. The change itself is ``PATCH /v1/subscriptions/{id}`` with ``product_id``
(``polar.change_plan``); what follows (notices, paused editors, shared links, the founding discount) is the same
code that handles a change made in Polar's portal.

Nothing here reads interview content: counts and plan facts only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import billing, report_shares
from app.billing import usage
from app.models import BillingSubscription, Workspace


@dataclass
class Option:
    plan: billing.Plan
    interval: str                 # month | year
    price: str                    # what the payer pays after the change, in words
    later: str | None = None      # the list price once a founding customer's launch price ends
    up: bool = True               # costs more over a year than the plan they have now
    warnings: list[str] = field(default_factory=list)  # what stops or becomes read-only
    gains: list[str] = field(default_factory=list)     # plan features they get that they don't have now

    @property
    def key(self) -> str:
        return f"{self.plan.key}-{self.interval}"

    @property
    def label(self) -> str:
        return f"{self.plan.name}, {'yearly' if self.interval == 'year' else 'monthly'}"


def problem(sub: BillingSubscription | None, user_id) -> str | None:
    """Why this person can't change the plan here now, or None."""
    if sub is None or not billing.subscription_pays(sub):
        return "This workspace has no plan to change. Pick one on Billing."
    if sub.user_id != user_id:
        return "Only the person who pays for this plan can change it."
    if sub.status in billing.GRACE_STATUSES:
        return ("The last payment failed, so the plan can't change until it goes through. Update the card with "
                "Manage billing.")
    if sub.cancel_at_period_end:
        return "This plan is cancelled. Choose Keep the plan first, then change it."
    return None


def _year_value(plan: billing.Plan, interval: str) -> int:
    return plan.yearly_usd if interval == "year" else plan.price_usd * 12


def _money(usd: int) -> str:
    return f"${usd:,}"


def _linked(db: Session, sub: BillingSubscription) -> list[Workspace]:
    """Every workspace on this plan, oldest first (the order coverage uses)."""
    return list(db.scalars(select(Workspace).where(Workspace.billing_subscription_id == sub.id)
                           .order_by(Workspace.created_at, Workspace.id)))


def _price(sub: BillingSubscription, plan: billing.Plan, interval: str, now: datetime) -> tuple[str, str | None]:
    from app import ops
    founding = ops.launch_price_applies(sub, now) and plan.key in billing.launch_discounts(interval)
    if interval == "year":
        if founding:
            return (f"{_money(plan.launch_yearly_usd)} for the first year at the founding price",
                    f"then {_money(plan.yearly_usd)} a year")
        return f"{_money(plan.yearly_usd)} a year", None
    if founding:
        end = ops._add_months(sub.created_at or now, billing.LAUNCH_MONTHS)
        return (f"{_money(plan.launch_usd)} a month at the founding price",
                f"{_money(plan.price_usd)} a month from {billing._date(end)}")
    return f"{_money(plan.price_usd)} a month", None


def options(db: Session, ws: Workspace, sub: BillingSubscription, now: datetime | None = None) -> list[Option]:
    """Every plan and interval the payer could move to, except the one they have, with its effects."""
    now = now or billing.now()
    current = billing.PLANS[sub.plan]
    interval_now = sub.billing_interval or "month"
    intervals = ["month", "year"] if billing.yearly_ready() else ["month"]
    linked = _linked(db, sub)
    links = sum(report_shares.live_count(db, w.id) for w in linked)
    hours = usage.allowance(db, ws)
    have = {f.key for f in billing.built_features(current)}
    out = []
    for plan in billing.PLANS.values():
        for interval in intervals:
            if plan.key == sub.plan and interval == interval_now:
                continue
            if billing.product_for(plan.key, interval) is None:
                continue
            if billing.contact_only(plan.key):  # sold through a conversation, never switched to here
                continue
            price, later = _price(sub, plan, interval, now)
            opt = Option(plan, interval, price, later,
                         up=_year_value(plan, interval) > _year_value(current, interval_now))
            new = {f.key for f in billing.built_features(plan)}
            if len(linked) > plan.max_workspaces:
                kept = billing.covered_workspace_ids(db, sub)[:plan.max_workspaces]
                others = [w.name for w in linked if w.id not in kept]
                opt.warnings.append(
                    f"{plan.name} covers {plan.max_workspaces} workspace{'s' if plan.max_workspaces != 1 else ''}, "
                    f"so {', '.join(others)} become{'s' if len(others) == 1 else ''} read-only. Nothing in "
                    f"{'it' if len(others) == 1 else 'them'} is deleted, and you can choose which workspace the plan "
                    "covers on Billing.")
            for w in linked:
                n = len(billing.editors(db, w))
                if plan.max_members and n > plan.max_members:
                    opt.warnings.append(
                        f"{w.name} has {n} editors and {plan.name} includes {plan.max_members}. It is read-only "
                        "until an owner chooses who stays an editor; the others become viewers for now. Nobody is "
                        "removed.")
            lost = [billing.FEATURES[k].name for k in billing.FEATURES if k in have - new]
            if lost:
                opt.warnings.append(
                    "These stop taking new changes, and what they hold now stays: " + "; ".join(lost) + ".")
            if links and "report_sharing" in have - new:
                opt.warnings.append(f"{links} shared report link{'s stop' if links != 1 else ' stops'} working.")
            if hours is not None and plan.transcription_hours and hours.used_s > plan.transcription_hours * 3600:
                opt.warnings.append(
                    f"{hours.used_hours} hours are already transcribed this month and {plan.name} includes "
                    f"{plan.transcription_hours}, so new recordings wait until the hours reset.")
            opt.gains = [billing.FEATURES[k].name for k in billing.FEATURES if k in new - have]
            out.append(opt)
    return out


def find(db: Session, ws: Workspace, sub: BillingSubscription, plan_key: str, interval: str) -> Option | None:
    return next((o for o in options(db, ws, sub) if o.plan.key == plan_key and o.interval == interval), None)

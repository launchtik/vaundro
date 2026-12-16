"""Billing emails to a workspace's owners (hosted only, and only with email set up: app/mail.py).

Two notices, each sent once per trial or billing period (billing_notices):
- trial_ending: TRIAL_NOTICE_DAYS before a free trial ends, if the workspace still has no plan.
  A background thread checks once an hour (``start_background``).
- payment_failed: when Polar reports a failed payment (the subscription turns past_due). Called from
  app/billing/polar.py as the webhook is applied.

Polar, as merchant of record, sends its own receipts and payment emails too; these say what it means
for the workspace in Vaundro (it keeps working while Polar retries, it becomes read-only after the trial).
"""
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import audit, billing, mail
from app.config import get_settings
from app.db import SessionLocal
from app.models import BillingNotice, BillingSubscription, User, Workspace, WorkspaceMember

log = logging.getLogger(__name__)

TRIAL_NOTICE_DAYS = 3
INTERVAL_SECONDS = 3600


def enabled() -> bool:
    return billing.enabled() and mail.enabled()


def owner_emails(db: Session, ws_id) -> list[str]:
    return list(db.scalars(select(User.email).join(WorkspaceMember, WorkspaceMember.user_id == User.id).where(
        WorkspaceMember.workspace_id == ws_id, WorkspaceMember.role == "owner").order_by(User.email)))


def _claim(db: Session, ws_id, kind: str, period_key: str) -> bool:
    """Record that this notice goes out. False if it already went (also when two servers race)."""
    done = db.execute(insert(BillingNotice).values(workspace_id=ws_id, kind=kind, period_key=period_key)
                      .on_conflict_do_nothing().returning(BillingNotice.kind)).first()
    return done is not None


def _send(db: Session, ws: Workspace, kind: str, period_key: str, subject: str, body: str) -> bool:
    owners = owner_emails(db, ws.id)
    if not owners or not _claim(db, ws.id, kind, period_key):
        return False
    for to in owners:
        mail.queue(db, to, subject, body)
    audit.record(db, "billing.notice_sent", actor_email=get_settings().app_name, workspace_id=ws.id,
                 target=kind.replace("_", " "), recipients=len(owners))
    return True


def _billing_link(ws: Workspace) -> str:
    return mail.link(f"/w/{ws.slug}/billing")


def trial_ending(db: Session, now: datetime | None = None) -> int:
    """Queue the trial-ending notice for every workspace whose trial ends within TRIAL_NOTICE_DAYS. The caller commits."""
    if not enabled():
        return 0
    days = get_settings().hosted_trial_days
    if days <= 0:
        return 0
    now = now or billing.now()
    name = get_settings().app_name
    # Workspaces made in the window whose trial ends between now and TRIAL_NOTICE_DAYS from now.
    oldest, newest = now - timedelta(days=days), now - timedelta(days=days) + timedelta(days=TRIAL_NOTICE_DAYS)
    sent = 0
    for ws in db.scalars(select(Workspace).where(Workspace.created_at > oldest, Workspace.created_at <= newest)):
        st = billing.state(db, ws)
        if st.status != "trial" or st.trial_ends is None:
            continue
        left = st.trial_ends - now
        when = billing._date(st.trial_ends)
        body = f"""Hi,

The free trial of {ws.name} on {name} ends on {when}, in {_days(left)}.

After that the workspace becomes read-only until an owner picks a plan. Nothing is deleted: everyone
can still read and export it.

Pick a plan here:
{_billing_link(ws)}

You're getting this because you own {ws.name}.
"""
        if _send(db, ws, "trial_ending", st.trial_ends.date().isoformat(), f"Your {name} trial for {ws.name} ends {when}", body):
            sent += 1
    return sent


def _days(left: timedelta) -> str:
    d = max(1, round(left.total_seconds() / 86400))
    return "1 day" if d == 1 else f"{d} days"


def payment_failed(db: Session, sub: BillingSubscription) -> int:
    """Queue the failed-payment notice for the workspaces ``sub`` pays for. The caller commits."""
    if not enabled():
        return 0
    name = get_settings().app_name
    plan = billing.PLANS[sub.plan].name
    period = sub.current_period_start.date().isoformat() if sub.current_period_start else "unknown"
    sent = 0
    for ws in db.scalars(select(Workspace).where(Workspace.id.in_(billing.covered_workspace_ids(db, sub)))):
        body = f"""Hi,

The last payment for the {plan} plan of {ws.name} on {name} didn't go through.

Everything keeps working while Polar, our payment provider, tries the card again. To avoid the workspace
becoming read-only, an owner can update the card here:
{_billing_link(ws)}

You're getting this because you own {ws.name}.
"""
        if _send(db, ws, "payment_failed", period, f"Payment for {ws.name} on {name} didn't go through", body):
            sent += 1
    return sent


# --- background check -----------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def run_once() -> int:
    with SessionLocal() as db:
        n = trial_ending(db)
        db.commit()
        return n


def _loop(first_delay: float) -> None:
    wait = first_delay
    while not _stop.wait(wait):
        try:
            run_once()
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Billing notice check crashed")
        wait = INTERVAL_SECONDS


def start_background(first_delay: float = 120) -> bool:
    global _thread
    if not enabled():
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="billing-notices", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()

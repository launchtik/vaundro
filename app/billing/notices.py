"""Billing emails to a workspace's owners (hosted only, and only with email set up: app/mail.py).

Four notices, each sent once per trial, billing period or plan change (billing_notices):
- trial_ending: TRIAL_NOTICE_DAYS before a free trial ends, if the workspace still has no plan.
  A background thread checks once an hour (``start_background``).
- payment_failed: when Polar reports a failed payment (the subscription turns past_due). Called from
  app/billing/polar.py as the webhook is applied.
- plan_ended: when a plan that was paying ends (cancelled at the end of its period, unpaid after Polar's
  retries, revoked). The workspace is read-only now; nothing was deleted and it can be exported.
- plan_limits: when a plan changes to one that no longer fits the workspace (more editors than the new
  plan includes, or more workspaces than it covers). Says what an owner can choose. Also sent to a
  workspace's owners when the payer chooses another workspace for the plan instead (``coverage_moved``).
- hours_80 and hours_used_up (master plan step 13): when a finished transcription takes a plan month's (or
  the trial's) transcription hours to 80%, and when they run out. Sent once per plan month and plan
  (``hours_alert``, called from app/billing/usage.py as the transcription is counted). The second one offers
  the plan with more hours; Business, the largest, waits for the reset (add-ons come later).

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
from app.billing import usage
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


def plan_changed(db: Session, sub: BillingSubscription, before: tuple | None) -> int:
    """Queue plan_ended or plan_limits for the workspaces linked to ``sub`` after a webhook changed its plan,
    status or cancellation. ``before`` is (plan, status, cancel_at_period_end) before the change, None for a
    new subscription. The caller commits."""
    if not enabled() or before is None:
        return 0
    was_paying = before[1] in billing.PAID_STATUSES | billing.GRACE_STATUSES
    name = get_settings().app_name
    sent = 0
    linked = db.scalars(select(Workspace).where(Workspace.billing_subscription_id == sub.id)
                        .order_by(Workspace.created_at)).all()
    for ws in linked:
        st = billing.state(db, ws)
        link = _billing_link(ws)
        if was_paying and not billing.subscription_pays(sub):
            body = f"""Hi,

The plan for {ws.name} on {name} has ended, so the workspace is read-only now.

Nothing has been deleted. Everyone in the workspace can still read, search and export it, private
projects stay private, and owners can still manage members and billing. To make changes again, an
owner can pick a plan here:
{link}

You're getting this because you own {ws.name}.
"""
            key = f"{sub.id}:{(sub.ended_at or billing.now()).date().isoformat()}"
            if _send(db, ws, "plan_ended", key, f"The plan for {ws.name} on {name} has ended", body):
                sent += 1
        elif st.status in ("over_members", "over_workspaces") and before[0] != sub.plan:
            plan = billing.PLANS[sub.plan]
            if st.status == "over_members":
                what = (f"it has {st.members} editors and the {plan.name} plan includes {plan.max_members}. An "
                        f"owner can choose which {plan.max_members} stay active; the others become viewers, keep "
                        "reading everything they could before, and get their role back when the plan has room. "
                        "Or change the plan.")
            else:
                what = (f"the {plan.name} plan covers {plan.max_workspaces} workspace"
                        f"{'s' if plan.max_workspaces != 1 else ''}, and others use it. The person who pays can "
                        "choose this workspace instead, or an owner can pick another plan for it.")
            body = f"""Hi,

The plan for {ws.name} on {name} changed to {plan.name}, and {ws.name} is read-only until it fits:
{what}

Nothing has been deleted, private projects stay private, and the workspace can still be read and exported.
Choose here:
{link}

You're getting this because you own {ws.name}.
"""
            if _send(db, ws, "plan_limits", f"{sub.id}:{sub.plan}:{billing.now().date().isoformat()}",
                     f"{ws.name} on {name} needs a choice after the plan change", body):
                sent += 1
    return sent


def coverage_moved(db: Session, sub: BillingSubscription, dropped: Workspace, chosen: Workspace) -> bool:
    """Tell ``dropped``'s owners that the plan's payer chose ``chosen`` instead, so ``dropped`` is read-only
    now. The caller commits."""
    if not enabled():
        return False
    name = get_settings().app_name
    plan = billing.PLANS[sub.plan].name
    body = f"""Hi,

The person who pays for the {plan} plan chose it to cover {chosen.name} instead of {dropped.name} on {name}.
{dropped.name} is read-only now.

Nothing has been deleted. Everyone in {dropped.name} can still read, search and export it, private
projects stay private, and owners can still manage members and billing. To make changes again, an owner
can pick a plan for it here:
{_billing_link(dropped)}

You're getting this because you own {dropped.name}.
"""
    return _send(db, dropped, "plan_limits", f"{sub.id}:moved:{billing.now().isoformat()}",
                 f"{dropped.name} on {name} is read-only after a plan choice", body)


# --- transcription hours (step 13) -------------------------------------------------------------------

HOURS_WARN_AT = 0.8
NEXT_PLAN = {"trial": None, "starter": "team", "team": "business", "business": None}


def _hours_level(a: usage.Allowance) -> str | None:
    if a.left_s < usage.GRACE_SECONDS:   # what usage.upload_problem treats as "none left"
        return "hours_used_up"
    if a.used_s >= HOURS_WARN_AT * a.limit_s:
        return "hours_80"
    return None


def _upgrade(a: usage.Allowance, plan: billing.Plan) -> str:
    if a.trial:
        p = billing.PLANS
        return (f"Picking a plan under Billing adds hours right away: {p['starter'].name} includes "
                f"{p['starter'].transcription_hours} hours a month, {p['team'].name} "
                f"{p['team'].transcription_hours} and {p['business'].name} {p['business'].transcription_hours}.")
    nxt = billing.PLANS.get(NEXT_PLAN.get(plan.key) or "")
    if nxt is None:
        more = " If you need more before then, reply to this email." if get_settings().mail_reply_to else ""
        return f"They reset on {billing._date(a.resets)}. {plan.name} is the plan with the most hours.{more}"
    return (f"An owner can move to the {nxt.name} plan under Billing for {nxt.transcription_hours} hours a "
            f"month; it starts right away, and the hours already used this month count toward it. "
            f"Otherwise they reset on {billing._date(a.resets)}.")


def hours_alert(db: Session, ws: Workspace) -> str | None:
    """Email the owners when the transcription hours this plan month (or in the trial) reach 80%, and again
    when they run out. Each once per plan month and plan: a move to a bigger plan in the same month can warn
    again at its own 80%. On a Business plan the hours are shared, so every workspace the plan covers is told,
    and someone who owns several of them gets one email. Returns the kind sent, if any. The caller commits."""
    if not enabled():
        return None
    db.flush()
    st = billing.state(db, ws)
    a = usage.allowance(db, ws, st)
    if a is None or not a.limit_s:
        return None
    kind = _hours_level(a)
    if kind is None:
        return None
    plan = st.plan
    if a.trial:
        key, workspaces = "trial", [ws]
    else:
        sub = usage.paying_subscription(st)
        start, _ = usage.month_of(sub)
        key = f"{sub.id}:{plan.key}:{start.date().isoformat()}"
        ids = billing.covered_workspace_ids(db, sub)
        workspaces = list(db.scalars(select(Workspace).where(Workspace.id.in_(ids)).order_by(Workspace.created_at)))
    to: dict[str, Workspace] = {}  # each owner once, with the first workspace they own
    for w in workspaces:
        owners = owner_emails(db, w.id)
        if not owners or not _claim(db, w.id, kind, key):
            continue
        for addr in owners:
            to.setdefault(addr, w)
        audit.record(db, "billing.notice_sent", actor_email=get_settings().app_name, workspace_id=w.id,
                     target=kind.replace("_", " "), recipients=len(owners))
    if not to:
        return None
    name = get_settings().app_name
    shared = ""
    if len(workspaces) > 1:
        shared = (f"\nThe {plan.name} plan shares these hours across its workspaces: "
                  f"{', '.join(w.name for w in workspaces)}.\n")
    for addr, w in to.items():
        if kind == "hours_80":
            subject = f"{w.name} has used {a.percent}% of its transcription hours"
            body = f"""Hi,

{w.name} on {name} is at {a.percent}% of its transcription hours: {a.summary}
{shared}
When they run out, new recordings wait: they're kept, not deleted, and transcribed once the hours reset or
the plan changes. Pasting or importing transcripts never uses hours.

See the hours and the plan here:
{_billing_link(w)}

You're getting this because you own {w.name}.
"""
        else:
            subject = f"{w.name} has used all its transcription hours {a.period}"
            body = f"""Hi,

{w.name} on {name} has used all {a.limit_hours} hours of transcription {a.period}.
{shared}
New recordings wait until there are hours again: they're kept, not deleted. Pasting or importing
transcripts still works.

{_upgrade(a, plan)}
{_billing_link(w)}

You're getting this because you own {w.name}.
"""
        mail.queue(db, addr, subject, body)
    return kind


# --- background check -----------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def run_once() -> int:
    with SessionLocal() as db:
        n = trial_ending(db)
        db.commit()
    from app import report_shares  # a trial or plan can end without a webhook: stop links its plan no longer has
    with SessionLocal() as db:
        report_shares.sweep_all(db)
        db.commit()
    from app import onboarding, usage
    with SessionLocal() as db:
        usage.prune(db)        # the site's daily counts for the /ops funnel, kept USAGE_KEEP_DAYS
        onboarding.note_paid(db)  # in case a payment's webhook came before its workspace was linked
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

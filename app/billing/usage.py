"""Transcription hours on hosted plans (decided 16 December 2026: 10, 40 and 150 hours a month, 2 hours in the
free trial). Off unless billing is on (HOSTED=true, not the demo); self-hosted servers have no limit.

Each finished transcription adds a row to transcription_usage with its length in seconds, the workspace and
the subscription that paid for it then. A plan's hours this month are its subscription's rows since the
month started, so a Business plan's workspaces share one pool, and deleting a project or a transcript
doesn't give hours back. A trial's 2 hours are the workspace's own rows from before it had a plan. Failed or
stopped recordings add nothing.

The month runs from the day Polar's billing period started (current_period_start, from the webhook) and
resets on that day each month, also on yearly plans, whose hours are still per month.

Hours are checked twice: an upload is refused once none are left, and the worker holds a recording longer
than what's left before transcribing it (the web app can't read a recording's length: PyAV is only installed
with the transcribe extra). Two workers finishing at the same moment can go over by one recording.

A held recording is kept, never deleted: it waits (status "held") until the hours reset, the plan changes or
someone removes it. The same goes for a recording that reaches the worker while the workspace is read-only
because of its plan (it ended, or no longer fits). So a smaller or ended plan never throws away an upload.
"""
from __future__ import annotations

import calendar
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import billing
from app.models import BillingSubscription, TranscriptionUsage, Workspace

log = logging.getLogger(__name__)

# A recording may run this far past what's left: a 31-minute file still fits in "30 minutes left".
GRACE_SECONDS = 60


def _add_months(d: datetime, n: int) -> datetime:
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


def month_of(sub: BillingSubscription, now: datetime | None = None) -> tuple[datetime, datetime]:
    """The plan month that ``now`` falls in: (start, the moment the hours reset)."""
    now = now or billing.now()
    anchor = sub.current_period_start or sub.created_at or now
    k = (now.year - anchor.year) * 12 + now.month - anchor.month
    start = _add_months(anchor, k)
    if start > now:
        k -= 1
        start = _add_months(anchor, k)
    return start, _add_months(anchor, k + 1)


def fmt_length(seconds: float) -> str:
    """43 min, 1 h 5 min, 2 h."""
    m = int(round(max(seconds, 0) / 60))
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")


def fmt_hours(seconds: float) -> str:
    """Hours to one decimal: 6.2, 10, 0.1 (a few minutes rounds up so it never reads 0 once used)."""
    h = seconds / 3600
    if 0 < h < 0.1:
        h = 0.1
    s = f"{h:.1f}"
    return s[:-2] if s.endswith(".0") else s


@dataclass
class Allowance:
    limit_s: float
    used_s: float
    trial: bool = False
    resets: datetime | None = None   # None in the trial: its hours don't come back

    @property
    def left_s(self) -> float:
        return max(self.limit_s - self.used_s, 0.0)

    @property
    def limit_hours(self) -> str:
        return fmt_hours(self.limit_s)

    @property
    def used_hours(self) -> str:
        return fmt_hours(self.used_s)

    @property
    def period(self) -> str:
        return "in the free trial" if self.trial else "this month"

    @property
    def summary(self) -> str:
        """6.2 of 10 hours used this month. They reset on 3 January."""
        s = f"{self.used_hours} of {self.limit_hours} hours used {self.period}."
        if self.resets:
            s += f" They reset on {billing._date(self.resets)}."
        return s

    @property
    def percent(self) -> int:
        return min(100, int(round(100 * self.used_s / self.limit_s))) if self.limit_s else 100

    def after(self) -> str:
        """What the owner can do once the hours run out."""
        if self.trial:
            return "An owner can pick a plan under Billing to get more."
        return (f"They reset on {billing._date(self.resets)}, or an owner can change the plan under Billing."
                if self.resets else "An owner can change the plan under Billing.")


def paying_subscription(st: billing.PlanState) -> BillingSubscription | None:
    """The subscription that pays for this workspace now, if any (not one that ended or doesn't cover it)."""
    if st.subscription is None or st.status in ("lapsed", "none", "over_workspaces"):
        return None
    return st.subscription


def allowance(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> Allowance | None:
    """This workspace's transcription hours, or None when there's no limit (not hosted) or no plan."""
    if not billing.enabled():
        return None
    st = st or billing.state(db, ws)
    if st.plan is None or not st.plan.transcription_hours:
        return None
    limit = st.plan.transcription_hours * 3600.0
    if st.status == "trial":
        used = db.scalar(select(func.coalesce(func.sum(TranscriptionUsage.seconds), 0.0)).where(
            TranscriptionUsage.workspace_id == ws.id, TranscriptionUsage.billing_subscription_id.is_(None)))
        return Allowance(limit, float(used or 0), trial=True)
    sub = paying_subscription(st)
    if sub is None:
        return None
    start, resets = month_of(sub)
    used = db.scalar(select(func.coalesce(func.sum(TranscriptionUsage.seconds), 0.0)).where(
        TranscriptionUsage.billing_subscription_id == sub.id, TranscriptionUsage.recorded_at >= start))
    return Allowance(limit, float(used or 0), resets=resets)


def upload_problem(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> str | None:
    """Why a recording can't be uploaded now (no hours left), or None."""
    a = allowance(db, ws, st)
    if a is None or a.left_s >= GRACE_SECONDS:
        return None
    return f"This workspace has used all {a.limit_hours} hours of transcription {a.period}. {a.after()}"


def length_problem(db: Session, ws: Workspace, seconds: float) -> str | None:
    """Why a recording this long can't be transcribed now, or None. Checked by the worker before transcribing."""
    a = allowance(db, ws)
    if a is None or seconds <= a.left_s + GRACE_SECONDS:
        return None
    left = "no transcription time left" if a.left_s < GRACE_SECONDS else f"{fmt_length(a.left_s)} of transcription left"
    return (f"The recording is {fmt_length(seconds)} long, and this workspace has {left} {a.period}. "
            f"{a.after()}")


def hold_reason(db: Session, ws: Workspace, seconds: float) -> str | None:
    """Why the worker should keep a recording of this length waiting instead of transcribing it now, or None.
    Hosted only: the workspace is read-only because of its plan, or the recording doesn't fit in the hours left."""
    if not billing.enabled():
        return None
    st = billing.state(db, ws)
    if not st.writable:
        return ("Waiting: this workspace is read-only because of its plan, so the recording is kept and "
                "transcribed once an owner picks a plan under Billing.")
    problem = length_problem(db, ws, seconds)
    if problem:
        return "Waiting: " + problem[:1].lower() + problem[1:] + " The recording is kept until then."
    return None


def record(db: Session, ws: Workspace, job_id: uuid.UUID | None, seconds: float) -> None:
    """Count a finished transcription. The caller commits. Recorded on self-hosted servers too (it's only a
    length), so turning billing on later starts from the truth."""
    sub = paying_subscription(billing.state(db, ws)) if billing.enabled() else None
    db.add(TranscriptionUsage(workspace_id=ws.id, billing_subscription_id=sub.id if sub else None,
                              job_id=job_id, seconds=max(float(seconds), 0.0)))
    if billing.enabled():
        _alert(db, ws)


def _alert(db: Session, ws: Workspace) -> None:
    """The 80% and used-up emails (app/billing/notices.py). A problem there must never lose the transcript."""
    from app.billing import notices
    try:
        with db.begin_nested():
            notices.hours_alert(db, ws)
    except Exception:  # noqa: BLE001
        log.exception("Transcription hours alert failed for workspace %s", ws.id)

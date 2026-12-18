"""The conversion funnel on /ops (master plan step 39): from a visit to vaundro.com to a paid plan.

Five steps, each a plain count for a span of days:

1. visits to vaundro.com (``site_visit``: a page opened from another site or typed in) and
2. clicks through to the hosted app (``trial_cta``), both daily totals the site sends to ``POST /e``
   (app/usage.py);
3. free trials started: workspaces made in those days;
4. of those, how many added an interview of their own (not the sample project's), and
5. how many paid (``workspace_onboarding.first_paid_at``, migration 0048).

The first two are totals per day with nothing about who did it, so they can't be followed into the app: steps 1-2
and 3 are the same days, not the same people. Steps 3-5 follow the same workspaces. Nothing here reads a name, a
file or any interview text; workspaces whose members include an operator (OPERATOR_EMAILS) are left out, so test
workspaces don't count.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import User, Workspace, WorkspaceMember, WorkspaceOnboarding

WINDOWS = (7, 30, 90)   # days the operator can pick on /ops
WEEKS = 8               # weekly rows under the summary

STEPS = [
    ("visits", "Visits to vaundro.com"),
    ("clicks", "Clicked through to the app"),
    ("trials", "Started a free trial"),
    ("own_interview", "Added their own interview"),
    ("paid", "Paid"),
]


@dataclass
class Span:
    label: str
    start: date          # first day, inclusive (UTC)
    end: date            # last day, inclusive
    visits: int = 0
    clicks: int = 0
    trials: int = 0
    own_interview: int = 0
    paid: int = 0
    in_trial: int = 0    # trials started here that haven't reached their end yet
    days_to_interview: float | None = None   # median, for those that did it
    days_to_paid: float | None = None

    def count(self, key: str) -> int:
        return getattr(self, key)

    def share(self, key: str) -> int | None:
        """This step as a percentage of the step before it (None for the first, or when the one before is 0)."""
        keys = [k for k, _ in STEPS]
        i = keys.index(key)
        if i == 0:
            return None
        before = self.count(keys[i - 1])
        return round(100 * self.count(key) / before) if before else None


@dataclass
class Funnel:
    window: Span
    weeks: list[Span]
    site_counts: bool        # whether any site count has ever arrived
    trial_days: int


def _site(db: Session, since: date) -> dict[date, dict[str, int]]:
    rows = db.execute(text("SELECT day, event, total FROM usage_counts WHERE day >= :since "
                           "AND event IN ('site_visit', 'trial_cta')"), {"since": since}).all()
    out: dict[date, dict[str, int]] = {}
    for day, event, total in rows:
        out.setdefault(day, {})[event] = int(total)
    return out


def _workspaces(db: Session, since: datetime) -> list[tuple[datetime, WorkspaceOnboarding | None]]:
    from app import ops
    q = (select(Workspace.created_at, WorkspaceOnboarding)
         .outerjoin(WorkspaceOnboarding, WorkspaceOnboarding.workspace_id == Workspace.id)
         .where(Workspace.created_at >= since))
    staff = ops.operator_emails()
    if staff:
        q = q.where(Workspace.id.notin_(
            select(WorkspaceMember.workspace_id).join(User, User.id == WorkspaceMember.user_id)
            .where(func.lower(User.email).in_(staff))))
    return [(c, o) for c, o in db.execute(q).all()]


def _median_days(pairs: list[tuple[datetime, datetime]]) -> float | None:
    days = [max((b - a).total_seconds(), 0) / 86400 for a, b in pairs]
    return round(statistics.median(days), 1) if days else None


def _fill(span: Span, site: dict[date, dict[str, int]], spaces: list[tuple[datetime, WorkspaceOnboarding | None]],
          now: datetime, trial_days: int) -> Span:
    d = span.start
    while d <= span.end:
        span.visits += site.get(d, {}).get("site_visit", 0)
        span.clicks += site.get(d, {}).get("trial_cta", 0)
        d += timedelta(days=1)
    to_interview, to_paid = [], []
    for created, o in spaces:
        if not span.start <= created.astimezone(timezone.utc).date() <= span.end:
            continue
        span.trials += 1
        if trial_days > 0 and now < created + timedelta(days=trial_days):
            span.in_trial += 1
        if o is not None and o.first_own_transcript_at is not None:
            span.own_interview += 1
            to_interview.append((created, o.first_own_transcript_at))
        if o is not None and o.first_paid_at is not None:
            span.paid += 1
            to_paid.append((created, o.first_paid_at))
    span.days_to_interview = _median_days(to_interview)
    span.days_to_paid = _median_days(to_paid)
    return span


def build(db: Session, days: int = 30, now: datetime | None = None, trial_days: int = 14) -> Funnel:
    """The last ``days`` days (today included) and the last WEEKS weeks, Monday to Sunday, newest first."""
    from app import onboarding
    onboarding.note_paid(db)  # catch a payment whose webhook came before its workspace was linked
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(timezone.utc).date()
    days = days if days in WINDOWS else 30
    monday = today - timedelta(days=today.weekday())
    first = min(today - timedelta(days=days - 1), monday - timedelta(weeks=WEEKS - 1))
    site = _site(db, first)
    spaces = _workspaces(db, datetime.combine(first, time.min, tzinfo=timezone.utc))
    window = _fill(Span(f"Last {days} days", today - timedelta(days=days - 1), today), site, spaces, now, trial_days)
    weeks = []
    for i in range(WEEKS):
        start = monday - timedelta(weeks=i)
        label = "This week" if i == 0 else f"Week of {start.day} {start.strftime('%b')}"
        weeks.append(_fill(Span(label, start, min(start + timedelta(days=6), today)), site, spaces, now, trial_days))
    seen = bool(db.scalar(text("SELECT 1 FROM usage_counts WHERE event IN ('site_visit', 'trial_cta') LIMIT 1")))
    return Funnel(window=window, weeks=weeks, site_counts=seen, trial_days=trial_days)

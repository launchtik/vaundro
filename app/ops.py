"""The operator's admin dashboard (/ops): how the business and the server are doing, at a glance.

For the person who runs a Vaundro server, not for workspace owners. Off unless OPERATOR_EMAILS names
accounts, and those accounts also need two-factor sign-in on (``access()``). Never in the public demo.

Account details only. Everything here comes from billing rows (what Polar's webhooks last said), counts,
sizes, dates and statuses: no project, interview, participant, highlight, tag, report or AI text is read, and
none of it is shown. Customers are shown by workspace name and the email of the person who pays (or the first
owner), because that is who the operator would write to.

Revenue is worked out from each subscription's plan and the list prices in app/billing (the launch price for a
founding customer's first 12 months). Polar's dashboard has the amounts actually charged, refunds and taxes.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import billing, onboarding
from app.billing import usage as hours
from app.config import Settings, get_settings
from app.models import (
    BillingSubscription,
    RestoreDrill,
    TranscriptionUsage,
    User,
    Workspace,
    WorkspaceMember,
    WorkspaceOnboarding,
)

MAX_CUSTOMERS = 300      # rows on the page, newest workspaces first
DRILL_DUE_DAYS = 35      # a restore drill a month, with a few days' slack
RENEWAL_DAYS = 30


# --- who may open it ----------------------------------------------------------------------------------------

def operator_emails(settings: Settings | None = None) -> set[str]:
    s = settings or get_settings()
    return {e.strip().lower() for e in s.operator_emails.split(",") if e.strip()}


def is_operator(user: User | None, settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(user is not None and not s.demo_mode and user.email.lower() in operator_emails(s))


def access(user: User | None) -> str:
    """"open", "needs_2fa" (an operator account without two-factor sign-in) or "hidden" (everyone else)."""
    from app import two_factor
    if not is_operator(user):
        return "hidden"
    return "open" if two_factor.is_on(user) else "needs_2fa"


# --- revenue ------------------------------------------------------------------------------------------------

def _add_months(d: datetime, n: int) -> datetime:
    return hours._add_months(d, n)


def launch_price_applies(sub: BillingSubscription, now: datetime) -> bool:
    """A founding customer pays the launch price for its first LAUNCH_MONTHS months (yearly: the first year)."""
    if not sub.founding:
        return False
    start = sub.created_at or now
    return now < _add_months(start, billing.LAUNCH_MONTHS)


def monthly_value(sub: BillingSubscription, now: datetime) -> float:
    """What this subscription is worth a month at list prices, in US dollars (a yearly plan over 12)."""
    plan = billing.PLANS.get(sub.plan)
    if plan is None:
        return 0.0
    launch = launch_price_applies(sub, now)
    if sub.billing_interval == "year":
        return (plan.launch_yearly_usd if launch else plan.yearly_usd) / 12
    return float(plan.launch_usd if launch else plan.price_usd)


def charge_amount(sub: BillingSubscription, now: datetime) -> int:
    """What the next renewal charges at list prices: a month's or a year's price, at the price that applies then."""
    plan = billing.PLANS.get(sub.plan)
    if plan is None:
        return 0
    launch = launch_price_applies(sub, sub.current_period_end or now)
    if sub.billing_interval == "year":
        return plan.launch_yearly_usd if launch else plan.yearly_usd
    return plan.launch_usd if launch else plan.price_usd


@dataclass
class PlanLine:
    plan: str
    interval: str
    count: int = 0
    founding: int = 0
    mrr: float = 0.0


@dataclass
class Renewal:
    when: datetime
    plan: str
    interval: str
    amount: int
    payer: str


@dataclass
class Revenue:
    on: bool
    mrr: float = 0.0
    paying: int = 0
    ending: int = 0              # paying now, cancelled at period end
    ending_mrr: float = 0.0
    past_due: int = 0            # failed payment, Polar still retrying (not in MRR)
    past_due_mrr: float = 0.0
    new_30: int = 0
    ended_30: int = 0
    trial_ended_90: int = 0      # workspaces whose free trial ended in the last 90 days
    trial_converted_90: int = 0
    founding_used: int = 0
    founding_limit: int | None = None
    lines: list[PlanLine] = field(default_factory=list)
    renewals: list[Renewal] = field(default_factory=list)

    @property
    def arr(self) -> float:
        return self.mrr * 12

    @property
    def conversion(self) -> int | None:
        return round(100 * self.trial_converted_90 / self.trial_ended_90) if self.trial_ended_90 else None


def revenue(db: Session, now: datetime | None = None) -> Revenue:
    if not billing.enabled():
        return Revenue(on=False)
    now = now or billing.now()
    out = Revenue(on=True, founding_used=billing.founding_count(db), founding_limit=get_settings().launch_offer_limit)
    lines: dict[tuple[str, str], PlanLine] = {(k, iv): PlanLine(billing.PLANS[k].name, iv)
                                              for k in billing.PLANS for iv in billing.INTERVALS}
    payers = dict(db.execute(select(User.id, User.email)).all())
    since = now - timedelta(days=30)
    for sub in db.scalars(select(BillingSubscription)):
        if sub.status in billing.NEVER_STARTED_STATUSES:
            continue
        value = monthly_value(sub, now)
        if sub.created_at and sub.created_at >= since:
            out.new_30 += 1
        if sub.ended_at and sub.ended_at >= since:
            out.ended_30 += 1
        if sub.status in billing.GRACE_STATUSES:
            out.past_due += 1
            out.past_due_mrr += value
            continue
        if sub.status not in billing.PAID_STATUSES or sub.plan not in billing.PLANS:
            continue
        out.paying += 1
        out.mrr += value
        line = lines[(sub.plan, sub.billing_interval if sub.billing_interval in billing.INTERVALS else "month")]
        line.count += 1
        line.founding += int(sub.founding)
        line.mrr += value
        if sub.cancel_at_period_end:
            out.ending += 1
            out.ending_mrr += value
        elif sub.current_period_end and now <= sub.current_period_end <= now + timedelta(days=RENEWAL_DAYS):
            out.renewals.append(Renewal(sub.current_period_end, billing.PLANS[sub.plan].name, sub.billing_interval,
                                        charge_amount(sub, now), payers.get(sub.user_id, "(account deleted)")))
    out.lines = [ln for ln in lines.values() if ln.count]
    out.renewals.sort(key=lambda r: r.when)

    days = get_settings().hosted_trial_days
    if days > 0:
        # Trials that ended in the last 90 days, and how many of those workspaces have a plan that started.
        ended_from, ended_to = now - timedelta(days=days + 90), now - timedelta(days=days)
        rows = db.execute(select(Workspace.id, BillingSubscription.status)
                          .outerjoin(BillingSubscription, BillingSubscription.id == Workspace.billing_subscription_id)
                          .where(Workspace.created_at >= ended_from, Workspace.created_at < ended_to)).all()
        out.trial_ended_90 = len(rows)
        out.trial_converted_90 = sum(1 for _, st in rows if st and st not in billing.NEVER_STARTED_STATUSES)
    return out


# --- costs and margin ---------------------------------------------------------------------------------------

FIXED_COSTS = (("Railway", "cost_railway_usd"), ("R2 storage", "cost_r2_usd"), ("Resend", "cost_resend_usd"),
               ("Sentry", "cost_sentry_usd"), ("Other", "cost_other_usd"))
NO_PLAN = "No paying plan"


@dataclass
class CostLine:
    plan: str
    customers: int = 0       # paying plans, as in the revenue table
    workspaces: int = 0      # what the fixed costs are split by
    revenue: float = 0.0
    hours: float = 0.0       # audio hours transcribed this calendar month
    transcription: float = 0.0
    fixed: float = 0.0

    @property
    def margin(self) -> float:
        return self.revenue - self.transcription - self.fixed


@dataclass
class Costs:
    fixed: list[tuple[str, float]]
    per_hour: float
    since: datetime
    lines: list[CostLine]

    @property
    def fixed_total(self) -> float:
        return sum(v for _, v in self.fixed)

    @property
    def transcription(self) -> float:
        return sum(ln.transcription for ln in self.lines)

    @property
    def total(self) -> float:
        return self.fixed_total + self.transcription

    @property
    def revenue(self) -> float:
        return sum(ln.revenue for ln in self.lines)

    @property
    def margin(self) -> float:
        return self.revenue - self.total


def costs(db: Session, rev: Revenue, settings: Settings | None = None, now: datetime | None = None) -> Costs:
    """This month's estimated costs and margin per plan. Fixed costs come from settings and are split by workspace
    count; transcription is this calendar month's audio hours times COST_TRANSCRIPTION_PER_HOUR_USD, put on the
    plan whose subscription paid for each recording. Revenue is the revenue view's monthly figure."""
    s = settings or get_settings()
    now = now or billing.now()
    since = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    names = [p.name for p in billing.PLANS.values()] if billing.enabled() else []
    lines = {n: CostLine(n) for n in names + [NO_PLAN]}

    def line_for(plan: str | None, status: str | None = None) -> CostLine:
        ok = plan in billing.PLANS and billing.enabled() and (status is None or status in billing.PAID_STATUSES)
        return lines[billing.PLANS[plan].name] if ok else lines[NO_PLAN]

    for ln in rev.lines:                      # empty when billing is off
        lines[ln.plan].customers += ln.count
        lines[ln.plan].revenue += ln.mrr
    for plan, status, n in db.execute(
            select(BillingSubscription.plan, BillingSubscription.status, func.count(Workspace.id))
            .select_from(Workspace)
            .outerjoin(BillingSubscription, BillingSubscription.id == Workspace.billing_subscription_id)
            .group_by(BillingSubscription.plan, BillingSubscription.status)):
        line_for(plan, status).workspaces += n
    for plan, seconds in db.execute(
            select(BillingSubscription.plan, func.sum(TranscriptionUsage.seconds))
            .select_from(TranscriptionUsage)
            .outerjoin(BillingSubscription, BillingSubscription.id == TranscriptionUsage.billing_subscription_id)
            .where(TranscriptionUsage.recorded_at >= since).group_by(BillingSubscription.plan)):
        line_for(plan).hours += float(seconds or 0) / 3600

    fixed = [(label, float(getattr(s, key))) for label, key in FIXED_COSTS]
    fixed_total = sum(v for _, v in fixed)
    workspaces = sum(ln.workspaces for ln in lines.values())
    for ln in lines.values():
        ln.transcription = ln.hours * s.cost_transcription_per_hour_usd
        ln.fixed = fixed_total * ln.workspaces / workspaces if workspaces else 0.0
    return Costs(fixed=fixed, per_hour=s.cost_transcription_per_hour_usd, since=since, lines=list(lines.values()))


# --- customers ----------------------------------------------------------------------------------------------

STATUS_LABELS = {
    "unlimited": "No plan needed", "operator": "Operator's own", "active": "Active", "ending": "Cancelled, ends", "past_due": "Payment failed",
    "trial": "Trial", "none": "No plan", "lapsed": "Expired", "over_members": "Over editor limit",
    "over_workspaces": "Not covered by its plan",
}
ATTENTION = {"past_due", "lapsed", "over_members", "over_workspaces", "none"}


@dataclass
class Customer:
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    contact: str
    status: str
    plan: str | None
    interval: str | None
    founding: bool
    until: datetime | None        # trial end, or the end of a cancelled plan, or the next renewal
    editors: int
    editor_limit: int | None
    viewers: int
    hours_used: str | None
    hours_limit: str | None
    hours_percent: int | None
    stored_bytes: int
    steps: int
    sample: bool

    @property
    def label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    @property
    def attention(self) -> bool:
        return self.status in ATTENTION or (self.hours_percent or 0) >= 80


def _stored_bytes(db: Session) -> dict[uuid.UUID, int]:
    """Size on disk of each workspace's transcripts (sizes only; the database adds them up, nothing is read out)."""
    return dict(db.execute(text(
        "SELECT p.workspace_id, COALESCE(SUM(pg_column_size(t.body) + COALESCE(pg_column_size(t.segments), 0)), 0) "
        "FROM transcripts t JOIN projects p ON p.id = t.project_id GROUP BY p.workspace_id")).all())


def customers(db: Session, limit: int = MAX_CUSTOMERS) -> tuple[list[Customer], int]:
    """Workspaces, newest first (at most ``limit``), and how many there are in all."""
    total = db.scalar(select(func.count()).select_from(Workspace)) or 0
    wss = list(db.scalars(select(Workspace).order_by(Workspace.created_at.desc()).limit(limit)))
    ids = [w.id for w in wss]
    if not ids:
        return [], total
    roles = db.execute(select(WorkspaceMember.workspace_id, WorkspaceMember.role, func.count())
                       .where(WorkspaceMember.workspace_id.in_(ids))
                       .group_by(WorkspaceMember.workspace_id, WorkspaceMember.role)).all()
    viewers: dict[uuid.UUID, int] = {}
    editors: dict[uuid.UUID, int] = {}
    for wid, role, n in roles:
        target = viewers if role == "viewer" else editors
        target[wid] = target.get(wid, 0) + n
    first_owner = {}
    for wid, email in db.execute(select(WorkspaceMember.workspace_id, User.email)
                                 .join(User, User.id == WorkspaceMember.user_id)
                                 .where(WorkspaceMember.workspace_id.in_(ids), WorkspaceMember.role == "owner")
                                 .order_by(WorkspaceMember.created_at)).all():
        first_owner.setdefault(wid, email)
    payers = dict(db.execute(select(BillingSubscription.id, User.email)
                             .join(User, User.id == BillingSubscription.user_id)).all())
    progress = {o.workspace_id: o for o in db.scalars(select(WorkspaceOnboarding)
                                                      .where(WorkspaceOnboarding.workspace_id.in_(ids)))}
    stored = _stored_bytes(db)

    out = []
    for w in wss:
        st = billing.state(db, w)
        a = hours.allowance(db, w, st)
        sub = st.subscription
        until = st.trial_ends
        if sub is not None and st.status in ("active", "ending", "past_due"):
            until = sub.current_period_end
        elif sub is not None and st.status == "lapsed":
            until = sub.ended_at or sub.current_period_end
        o = progress.get(w.id)
        out.append(Customer(
            id=w.id, name=w.name, slug=w.slug, created_at=w.created_at,
            contact=payers.get(w.billing_subscription_id) or first_owner.get(w.id, ""),
            status=st.status, plan=st.plan.name if st.plan else None,
            interval=sub.billing_interval if sub is not None else None, founding=bool(sub and sub.founding),
            until=until, editors=editors.get(w.id, 0),
            editor_limit=st.plan.max_members if st.plan else None, viewers=viewers.get(w.id, 0),
            hours_used=a.used_hours if a else None, hours_limit=a.limit_hours if a else None,
            hours_percent=a.percent if a else None, stored_bytes=int(stored.get(w.id, 0)),
            steps=onboarding.step_reached(o), sample=bool(o and o.sample_opened_at)))
    return out, total


def status_counts(rows: list[Customer]) -> list[tuple[str, int]]:
    order = ["trial", "operator", "active", "ending", "past_due", "over_members", "over_workspaces", "lapsed", "none", "unlimited"]
    counts = {s: sum(1 for r in rows if r.status == s) for s in order}
    return [(STATUS_LABELS[s], n) for s, n in counts.items() if n]


# --- infrastructure -----------------------------------------------------------------------------------------

@dataclass
class Infra:
    db_bytes: int
    transcribe: str
    workers: list[tuple[str, datetime, bool]]           # (id, last seen, alive)
    jobs: dict[str, int]                                 # status -> count, recordings not yet finished
    oldest_queued: datetime | None
    failed_7d: int
    done_7d: int
    backups: dict
    backup_problems: list[str]
    last_drill: RestoreDrill | None
    drill_due: bool
    alerts_on: bool
    open_alerts: list[tuple[str, datetime]]
    railway: dict
    mail_on: bool
    mail_backend: str
    responses: dict  # app.ops_responses.summary: email in 24 hours, recordings retried/failed by the server


def last_drill(db: Session) -> RestoreDrill | None:
    return db.scalars(select(RestoreDrill).order_by(RestoreDrill.done_at.desc(), RestoreDrill.id.desc()).limit(1)).first()


def record_drill(db: Session, recorded_by: str | None, copy_key: str | None = None) -> RestoreDrill:
    """Note that a restore drill was done today. The caller commits."""
    key = (copy_key or "").strip()[:300] or None
    d = RestoreDrill(copy_key=key, recorded_by=recorded_by)
    db.add(d)
    db.flush()
    return d


def infrastructure(db: Session, settings: Settings | None = None, now: datetime | None = None) -> Infra:
    from app import alerts, backups, mail, ops_responses, railway_audit
    s = settings or get_settings()
    now = now or billing.now()
    workers = [(wid, seen, now - seen < timedelta(minutes=5)) for wid, seen in db.execute(text(
        "SELECT id, seen_at FROM transcription_workers WHERE seen_at > now() - interval '7 days' ORDER BY seen_at DESC"))]
    jobs = dict(db.execute(text("SELECT status, count(*) FROM transcription_jobs "
                                "WHERE status IN ('uploading', 'queued', 'running', 'held') GROUP BY status")).all())
    oldest = db.scalar(text("SELECT min(created_at) FROM transcription_jobs WHERE status = 'queued'"))
    week = db.execute(text("SELECT count(*) FILTER (WHERE status = 'failed'), count(*) FILTER (WHERE status = 'done') "
                           "FROM transcription_jobs WHERE created_at > now() - interval '7 days'")).one()
    drill = last_drill(db)
    b = backups.status(db, s)
    return Infra(
        db_bytes=int(db.scalar(text("SELECT pg_database_size(current_database())")) or 0),
        transcribe=s.transcribe, workers=workers, jobs={k: int(v) for k, v in jobs.items()}, oldest_queued=oldest,
        failed_7d=int(week[0] or 0), done_7d=int(week[1] or 0),
        backups=b, backup_problems=[title for _, title, _ in backups.health(db, s)],
        last_drill=drill,
        drill_due=bool(b["enabled"]) and (drill is None or now - drill.done_at > timedelta(days=DRILL_DUE_DAYS)),
        alerts_on=alerts.enabled(s),
        open_alerts=[(r.title, r.since) for r in db.execute(text("SELECT title, since FROM alert_state ORDER BY since"))],
        railway=railway_audit.status(db, s), mail_on=mail.can_send(s), mail_backend=s.mail_backend,
        responses=ops_responses.summary(db))


# --- formatting ---------------------------------------------------------------------------------------------

def size(n: int | None) -> str:
    """1.2 GB, 340 MB, 12 kB, 0 B."""
    n = int(n or 0)
    for unit, step in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if n >= step:
            v = n / step
            return f"{v:.1f} {unit}" if v < 10 else f"{v:.0f} {unit}"
    return f"{n} B"


def money(v: float) -> str:
    """$1,234 or $12.50 (cents only when there are some); -$40 for a loss."""
    sign, v = ("-" if v <= -0.005 else ""), abs(v)
    return sign + (f"${v:,.0f}" if abs(v - round(v)) < 0.005 else f"${v:,.2f}")


def ago(when: datetime | None, now: datetime | None = None) -> str:
    if when is None:
        return "never"
    secs = max(((now or billing.now()) - when).total_seconds(), 0)
    if secs < 120:
        return "just now"
    if secs < 7200:
        return f"{int(secs // 60)} min ago"
    if secs < 172800:
        return f"{int(secs // 3600)} h ago"
    return f"{int(secs // 86400)} days ago"

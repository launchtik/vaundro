"""The usage page of a workspace (/w/{slug}/usage): what it uses of its plan, for every member to see.

Part of the account center (master plan step 36). It shows numbers only: hours transcribed, recordings waiting,
editors and viewers, open invites, the API limit, and (for owners) how much research the workspace holds. It
reads no interview content, so it never needs more than a member's own access.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import auth, billing, deletion, recycle_bin
from app.api.deps import SessionDep
from app.billing import usage as plan_usage
from app.models import Project, TranscriptionJob, TranscriptionUsage, User, WorkspaceInvite, WorkspaceMember
from app.web import WebUser, _render, _ws

router = APIRouter(include_in_schema=False)

HISTORY_MONTHS = 6


def _month_starts(now: datetime, n: int) -> list[datetime]:
    """The first moment of this month and the n - 1 months before it, oldest first (UTC)."""
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append(datetime(y, m, 1, tzinfo=timezone.utc))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def hours_by_month(db: Session, ws_id, now: datetime | None = None, months: int = HISTORY_MONTHS) -> list[tuple[datetime, float]]:
    """Seconds transcribed for this workspace in each of the last ``months`` calendar months (UTC), oldest first."""
    starts = _month_starts(now or datetime.now(timezone.utc), months)
    rows = db.execute(
        select(func.date_trunc("month", TranscriptionUsage.recorded_at, "UTC").label("m"),
               func.sum(TranscriptionUsage.seconds))
        .where(TranscriptionUsage.workspace_id == ws_id, TranscriptionUsage.recorded_at >= starts[0])
        .group_by("m")).all()
    got = {(r[0].year, r[0].month): float(r[1] or 0) for r in rows}
    return [(s, got.get((s.year, s.month), 0.0)) for s in starts]


def recordings(db: Session, ws_id) -> dict[str, int]:
    """Recordings of this workspace by state: waiting for hours (held), queued or running, failed."""
    projects = select(Project.id).where(Project.workspace_id == ws_id)
    rows = db.execute(select(TranscriptionJob.status, func.count()).where(TranscriptionJob.project_id.in_(projects))
                      .group_by(TranscriptionJob.status)).all()
    by = {s: n for s, n in rows}
    return {"held": by.get("held", 0), "working": by.get("queued", 0) + by.get("running", 0),
            "failed": by.get("failed", 0)}


def open_invites(db: Session, ws_id) -> int:
    """Invites not yet used and not expired, of any role."""
    return db.scalar(select(func.count()).select_from(WorkspaceInvite).where(
        WorkspaceInvite.workspace_id == ws_id, WorkspaceInvite.accepted_at.is_(None),
        WorkspaceInvite.expires_at > datetime.now(timezone.utc))) or 0


@router.get("/w/{slug}/usage", response_class=HTMLResponse)
def usage_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    st = getattr(request.state, "plan_state", None) or billing.state(db, ws)
    is_owner = auth.has_role(request.state.role, "owner")
    roles = dict(db.execute(select(WorkspaceMember.role, func.count()).where(WorkspaceMember.workspace_id == ws.id)
                            .group_by(WorkspaceMember.role)).all())
    editors = roles.get("owner", 0) + roles.get("editor", 0)
    plan = st.plan if st.hosted else None
    linked = org_usage = None
    if st.hosted and st.subscription is not None and plan is not None and plan.max_workspaces > 1:
        linked = len(billing.covered_workspace_ids(db, st.subscription))
        from app import org
        org_usage = any(s.id == st.subscription.id for s in org.manageable(db, user))
    history = hours_by_month(db, ws.id)
    return _render(
        request, "usage.html", ws=ws, st=st, plan=plan,
        hours=plan_usage.allowance(db, ws, st) if st.hosted else None,
        history=history, history_max=max([s for _, s in history] + [1.0]), fmt_hours=plan_usage.fmt_hours,
        recordings=recordings(db, ws.id),
        editors=editors, viewers=roles.get("viewer", 0), free_viewers=billing.FREE_VIEWERS,
        invites=open_invites(db, ws.id) if is_owner else None,
        linked=linked, org_usage=org_usage,
        api_per_minute=plan.api_per_minute if plan else None,
        counts=deletion.workspace_counts(db, ws) if is_owner else None,
        in_bin=recycle_bin.count(db, ws.id) if is_owner and recycle_bin.enabled() else None,
    )


def plan_label(st: billing.PlanState) -> str | None:
    """A few words on a workspace's plan for the account page, or None when this server has no plans."""
    if not st.hosted:
        return None
    sub = st.subscription
    name = st.plan.name if st.plan else ""
    if st.status == "active":
        return f"{name}, renews {billing._date(sub.current_period_end)}" if sub and sub.current_period_end else name
    if st.status == "ending":
        return f"{name}, cancelled, ends {billing._date(sub.current_period_end)}" if sub and sub.current_period_end \
            else f"{name}, cancelled"
    if st.status == "past_due":
        return f"{name}, payment failed"
    if st.status == "operator":
        return "Operator's workspace, no plan needed"
    if st.status == "trial":
        return f"Free trial until {billing._date(st.trial_ends)}"
    return "Read-only: no plan covers it" if st.status in ("none", "lapsed", "over_workspaces") \
        else "Read-only: too many editors"


def workspace_rows(db: Session, memberships, user_id=None) -> list[dict]:
    """The account center's list: each workspace, the reader's role, its plan, and what the reader can do there.

    ``pays``: the reader pays for the plan, so they change it, its card and its invoices, and cancel it.
    ``can_change``: the plan can be changed now (not cancelled, no failed payment; see ``plan_change.problem``).
    ``in_bin``: how many items are in the recycle bin, for owners only (it may hold private projects' items), None
    when the bin is off."""
    from app.billing import plan_change
    rows = []
    for w, r in memberships:
        st = billing.state(db, w)
        sub = st.subscription
        pays = bool(st.hosted and sub is not None and user_id is not None and sub.user_id == user_id
                    and billing.subscription_pays(sub))
        rows.append(dict(ws=w, role=r, plan=plan_label(st), hosted=st.hosted, pays=pays,
                         other_pays=bool(st.hosted and not pays and billing.subscription_pays(sub)),
                         can_change=pays and plan_change.problem(sub, user_id) is None,
                         ending=pays and sub.cancel_at_period_end,
                         in_bin=recycle_bin.count(db, w.id) if r == "owner" and recycle_bin.enabled() else None))
    return rows

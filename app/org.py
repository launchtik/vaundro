"""Organization admin for Business plans (master plan step 72, docs/organization.md).

A Business subscription covers up to 5 workspaces (``billing.covered_workspace_ids``). Its payer, and the
organization admins the payer adds (``org_admins``, migration 0051), manage the members of all of them in one
place, /org (``app/org_web.py``), and see what they use of the plan at /org/usage (step 73). This module never
reads research: only workspaces, members, roles, invites and usage numbers. An organization admin sees a
workspace's content only as one of its members.
"""
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import audit, auth, billing, workspace_rules
from app.models import (ApiToken, BillingSubscription, OrgAdmin, TranscriptionUsage, User, Workspace, WorkspaceInvite,
                        WorkspaceMember)


def _manages(sub: BillingSubscription) -> bool:
    return billing.subscription_pays(sub) and "org_admin" in billing.PLANS[sub.plan].features


def manageable(db: Session, user: User) -> list[BillingSubscription]:
    """The Business subscriptions ``user`` pays for or is an organization admin of. None when not hosted."""
    if not billing.enabled():
        return []
    admin_of = select(OrgAdmin.billing_subscription_id).where(OrgAdmin.user_id == user.id)
    subs = db.scalars(select(BillingSubscription).where(or_(
        BillingSubscription.user_id == user.id, BillingSubscription.id.in_(admin_of)))
        .order_by(BillingSubscription.created_at))
    return [s for s in subs if _manages(s)]


def get(db: Session, user: User, sub_id: uuid.UUID) -> BillingSubscription:
    """The subscription, if ``user`` may manage it; otherwise 404 (don't reveal that it exists)."""
    sub = next((s for s in manageable(db, user) if s.id == sub_id), None)
    if sub is None:
        raise HTTPException(404, "not found")
    return sub


def is_payer(sub: BillingSubscription, user: User) -> bool:
    return sub.user_id == user.id


def workspaces(db: Session, sub: BillingSubscription) -> list[Workspace]:
    ids = billing.covered_workspace_ids(db, sub)
    return list(db.scalars(select(Workspace).where(Workspace.id.in_(ids)).order_by(Workspace.name))) if ids else []


@dataclass
class Person:
    user: User
    roles: dict = field(default_factory=dict)  # workspace id -> role


@dataclass
class Overview:
    sub: BillingSubscription
    workspaces: list[Workspace]
    people: list[Person]
    invites: dict  # workspace id -> open invites
    admins: list[OrgAdmin]

    @property
    def in_several(self) -> list[Person]:
        return [p for p in self.people if len(p.roles) > 1]


def overview(db: Session, sub: BillingSubscription) -> Overview:
    wss = workspaces(db, sub)
    ids = [w.id for w in wss]
    people: dict[uuid.UUID, Person] = {}
    invites: dict = {i: [] for i in ids}
    if ids:
        for m in db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id.in_(ids))):
            people.setdefault(m.user_id, Person(m.user)).roles[m.workspace_id] = m.role
        for inv in db.scalars(select(WorkspaceInvite).where(
                WorkspaceInvite.workspace_id.in_(ids), WorkspaceInvite.accepted_at.is_(None),
                WorkspaceInvite.expires_at > auth.now()).order_by(WorkspaceInvite.created_at)):
            invites[inv.workspace_id].append(inv)
    admins = list(db.scalars(select(OrgAdmin).where(OrgAdmin.billing_subscription_id == sub.id)
                             .order_by(OrgAdmin.created_at)))
    return Overview(sub, wss, sorted(people.values(), key=lambda p: p.user.email), invites, admins)


# --- membership rules, shared with the workspace Members page (app/web_auth.py) -----------------------

def role_change_problem(db: Session, ws: Workspace, m: WorkspaceMember, role: str, *, self_: bool) -> str | None:
    """Why ``m`` can't be given ``role`` in ``ws`` (None if they can). Lock the workspace first."""
    if m.role == "owner" and role != "owner" and auth.owner_count(db, ws.id) <= 1:
        return "A workspace needs at least one owner. Make someone else owner first."
    if m.role == "owner" and role != "owner" and (problem := billing.payer_leaving_problem(
            db, ws, m.user, self_=self_, demoting=True)):
        return problem
    if m.role == "viewer" and role != "viewer" and billing.FREE_VIEWERS:
        return billing.member_limit_problem(db, ws, role=role)
    return None


def removal_problem(db: Session, ws: Workspace, m: WorkspaceMember, *, self_: bool) -> str | None:
    """Why ``m`` can't leave or be removed from ``ws`` (None if they can). Lock the workspace first."""
    if m.role == "owner" and auth.owner_count(db, ws.id) <= 1:
        return "A workspace needs at least one owner. Make someone else owner first."
    return billing.payer_leaving_problem(db, ws, m.user, self_=self_)


# --- changes from /org; each one is recorded in every workspace it touches ----------------------------

def _covered(db: Session, sub: BillingSubscription, ws_id: uuid.UUID) -> Workspace:
    if ws_id not in billing.covered_workspace_ids(db, sub):
        raise HTTPException(404, "workspace not found")
    return db.get(Workspace, ws_id)


def add_person(db: Session, request: Request, actor: User, sub: BillingSubscription, email: str,
               ws_ids: list[uuid.UUID], role: str) -> list[str]:
    """Add someone with an account here to several covered workspaces. Returns one line per workspace."""
    if role not in auth.ROLES:
        raise HTTPException(400, "role must be owner, editor or viewer")
    person = db.scalar(select(User).where(User.email == auth.normalize_email(email)))
    if person is None:
        return ["Nobody has an account with that email yet. Invite them from a workspace's Members page."]
    if auth.address_in_doubt(person):
        return [f"{person.email} hasn't been checked yet. Invite them from a workspace's Members page."]
    out = []
    for ws_id in dict.fromkeys(ws_ids):
        ws = _covered(db, sub, ws_id)
        auth.lock_workspace(db, ws.id)
        if auth.member_role(db, person, ws.id):
            out.append(f"{ws.name}: already a member.")
        elif problem := (workspace_rules.join_problem(ws, person.email)
                         or billing.member_limit_problem(db, ws, role=role)):
            out.append(f"{ws.name}: {problem}")
        else:
            auth.add_member(db, ws.id, person.id, role)
            audit.record(db, "member.added", request=request, actor=actor, workspace_id=ws.id,
                         target=person.email, role=role, via="organization admin")
            out.append(f"{ws.name}: added as {role}.")
    return out


def change_role(db: Session, request: Request, actor: User, sub: BillingSubscription, ws_id: uuid.UUID,
                user_id: uuid.UUID, role: str) -> str:
    if role not in auth.ROLES:
        raise HTTPException(400, "role must be owner, editor or viewer")
    ws = _covered(db, sub, ws_id)
    auth.lock_workspace(db, ws.id)
    m = db.get(WorkspaceMember, (ws.id, user_id))
    if m is None:
        raise HTTPException(404, "member not found")
    if problem := role_change_problem(db, ws, m, role, self_=user_id == actor.id):
        return f"{ws.name}: {problem}"
    old = m.role
    if old != role or m.custom_role_id is not None:
        m.role, m.paused_role, m.custom_role_id = role, None, None  # a role set here replaces a custom role (step 74)
        audit.record(db, "member.role_changed", request=request, actor=actor, workspace_id=ws.id,
                     target=m.user.email, old_role=old, new_role=role, via="organization admin")
    return f"{m.user.email} is now {role} in {ws.name}."


def remove_everywhere(db: Session, request: Request, actor: User, sub: BillingSubscription,
                      user_id: uuid.UUID) -> list[str]:
    """Take someone out of every covered workspace they can leave. Returns one line per workspace."""
    out = []
    for ws in workspaces(db, sub):
        auth.lock_workspace(db, ws.id)
        m = db.get(WorkspaceMember, (ws.id, user_id))
        if m is None:
            continue
        if problem := removal_problem(db, ws, m, self_=user_id == actor.id):
            out.append(f"{ws.name}: {problem}")
            continue
        audit.record(db, "member.left" if user_id == actor.id else "member.removed", request=request,
                     actor=actor, workspace_id=ws.id, target=m.user.email, role=m.role, via="organization admin")
        auth.forget_project_access(db, ws.id, user_id)
        db.delete(m)
        out.append(f"{ws.name}: removed.")
    return out or ["They aren't in any of these workspaces."]


def add_admin(db: Session, request: Request, actor: User, sub: BillingSubscription, email: str) -> str:
    person = db.scalar(select(User).where(User.email == auth.normalize_email(email)))
    if person is None:
        return "Nobody has an account with that email yet. Ask them to sign up first."
    if auth.address_in_doubt(person):
        return (f"{person.email} hasn't been checked yet. Ask them to choose a new password with “Forgot your "
                "password?” on the log-in page, which checks it.")
    if person.id == sub.user_id or db.get(OrgAdmin, (sub.id, person.id)):
        return f"{person.email} already manages this organization."
    db.add(OrgAdmin(billing_subscription_id=sub.id, user_id=person.id, added_by=actor.id))
    for ws in workspaces(db, sub):
        audit.record(db, "org_admin.added", request=request, actor=actor, workspace_id=ws.id, target=person.email)
    return f"{person.email} is now an organization admin."


def remove_admin(db: Session, request: Request, actor: User, sub: BillingSubscription, user_id: uuid.UUID) -> str:
    a = db.get(OrgAdmin, (sub.id, user_id))
    if a is None:
        raise HTTPException(404, "not found")
    email = a.user.email
    for ws in workspaces(db, sub):
        audit.record(db, "org_admin.removed", request=request, actor=actor, workspace_id=ws.id, target=email)
    db.delete(a)
    return f"{email} is no longer an organization admin."


# --- usage (master plan step 73, /org/usage) ---------------------------------------------------------

API_DAYS = 30


@dataclass
class WorkspaceUsage:
    ws: Workspace
    used_s: float = 0.0  # this plan month, from this subscription's pool
    editors: int = 0     # owners and editors
    viewers: int = 0


@dataclass
class Usage:
    sub: BillingSubscription
    limit_s: float
    used_s: float                 # the whole pool this plan month: equals billing.usage.allowance(...).used_s
    resets: datetime
    workspaces: list[WorkspaceUsage]
    elsewhere_s: float            # pool hours used by workspaces no longer on the plan
    history: list[tuple[datetime, dict, float]]  # (month start, workspace id -> seconds, total), oldest first
    api_per_minute: int
    api_tokens: int               # tokens held by members of the covered workspaces
    api_tokens_used: int          # ... used in the last API_DAYS days

    @property
    def left_s(self) -> float:
        return max(self.limit_s - self.used_s, 0.0)

    @property
    def percent(self) -> int:
        return min(100, int(round(100 * self.used_s / self.limit_s))) if self.limit_s else 100


def usage(db: Session, sub: BillingSubscription, now: datetime | None = None, months: int = 6) -> Usage:
    """What a Business subscription's workspaces use of its plan. Numbers only, never research.

    Hours are the subscription's ``transcription_usage`` rows (the pool every covered workspace draws on), so a
    workspace outside the plan never counts and the total is the same as each workspace's allowance."""
    from app.account_web import _month_starts
    from app.billing import usage as plan_usage
    now = now or billing.now()
    plan = billing.PLANS[sub.plan]
    wss = workspaces(db, sub)
    by_id = {w.id: WorkspaceUsage(w) for w in wss}
    start, resets = plan_usage.month_of(sub, now)
    pool = TranscriptionUsage.billing_subscription_id == sub.id
    used = dict(db.execute(select(TranscriptionUsage.workspace_id, func.sum(TranscriptionUsage.seconds))
                           .where(pool, TranscriptionUsage.recorded_at >= start)
                           .group_by(TranscriptionUsage.workspace_id)).all())
    for ws_id, s in used.items():
        if ws_id in by_id:
            by_id[ws_id].used_s = float(s or 0)
    total = float(sum(s or 0 for s in used.values()))
    if by_id:
        for ws_id, role, n in db.execute(select(WorkspaceMember.workspace_id, WorkspaceMember.role, func.count())
                                         .where(WorkspaceMember.workspace_id.in_(by_id))
                                         .group_by(WorkspaceMember.workspace_id, WorkspaceMember.role)):
            if role == "viewer":
                by_id[ws_id].viewers += n
            else:
                by_id[ws_id].editors += n

    starts = _month_starts(now, months)
    m = func.date_trunc("month", TranscriptionUsage.recorded_at, "UTC")
    per: dict = {}
    for month, ws_id, s in db.execute(select(m, TranscriptionUsage.workspace_id, func.sum(TranscriptionUsage.seconds))
                                      .where(pool, TranscriptionUsage.recorded_at >= starts[0])
                                      .group_by(m, TranscriptionUsage.workspace_id)):
        per.setdefault((month.year, month.month), {})[ws_id] = float(s or 0)
    history = [(s, per.get((s.year, s.month), {}), sum(per.get((s.year, s.month), {}).values())) for s in starts]

    members = select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id.in_(by_id)).distinct()
    tokens = db.execute(select(func.count(), func.count().filter(ApiToken.last_used_at >= now - timedelta(days=API_DAYS)))
                        .where(ApiToken.user_id.in_(members))).one() if by_id else (0, 0)
    return Usage(sub, plan.transcription_hours * 3600.0, total, resets, list(by_id.values()),
                 total - sum(w.used_s for w in by_id.values()), history, plan.api_per_minute,
                 tokens[0], tokens[1])

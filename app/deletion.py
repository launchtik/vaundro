"""Self-service deletion of workspaces and accounts.

Deleting a workspace removes everything in it in one statement (the foreign keys
cascade): projects, transcripts, highlights, tags, saved AI results, the saved AI
key, members and invites. The audit log and the transcript access log keep their
rows (they have no foreign keys and are kept for at least a year).

Deleting an account removes the user, their sessions and API tokens, their
memberships, and every invite that holds their email address (ones they accepted,
and ones still waiting for that address in other people's workspaces), so the
address is left only in the logs. Workspaces where they are the only member are
deleted with it. What they wrote in workspaces other people keep stays there,
without their name (tests/test_verified_deletion.py checks all of this).
Workspaces where they are the only owner but other people are members block the
deletion: they must make someone else owner, or delete the workspace, first, so
nobody else's work disappears without a decision.
"""
from dataclasses import dataclass, field

from fastapi import Request
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app import audit, auth, billing
from app.models import (BillingSubscription, Highlight, Project, Tag, Transcript, User, Workspace, WorkspaceInvite,
                        WorkspaceMember)


def workspace_counts(db: Session, ws: Workspace) -> dict:
    projects = select(Project.id).where(Project.workspace_id == ws.id)
    return {
        "projects": db.scalar(select(func.count()).select_from(Project).where(Project.workspace_id == ws.id)) or 0,
        "transcripts": db.scalar(select(func.count()).select_from(Transcript)
                                 .where(Transcript.project_id.in_(projects))) or 0,
        "highlights": db.scalar(select(func.count()).select_from(Highlight)
                                .where(Highlight.project_id.in_(projects))) or 0,
        "tags": db.scalar(select(func.count()).select_from(Tag).where(Tag.workspace_id == ws.id)) or 0,
    }


def plan_problem(db: Session, ws: Workspace) -> str | None:
    """Hosted plans: why ``ws`` can't be deleted yet, or None. Its plan's Billing page is the only place to cancel it,
    so a plan that keeps renewing and covers no other workspace must be cancelled first."""
    sub = db.get(BillingSubscription, ws.billing_subscription_id) if ws.billing_subscription_id else None
    if not billing.enabled() or not billing.subscription_pays(sub) or sub.cancel_at_period_end:
        return None
    if db.scalar(select(func.count()).select_from(Workspace).where(Workspace.billing_subscription_id == sub.id,
                                                                    Workspace.id != ws.id)):
        return None
    return ("This workspace's plan keeps renewing. Cancel it under Billing first (the person who pays for it can), "
            "then delete the workspace: nothing is charged after the plan ends.")


def delete_workspace(db: Session, ws: Workspace, *, request: Request | None = None, actor: User | None = None,
                     reason: str | None = None) -> dict:
    """Delete a workspace and everything in it. The caller checks the owner role and commits."""
    counts = workspace_counts(db, ws)
    audit.record(db, "workspace.deleted", request=request, actor=actor, workspace_id=ws.id, target=ws.name,
                 slug=ws.slug, reason=reason, **counts)
    db.execute(delete(Workspace).where(Workspace.id == ws.id))
    return counts


@dataclass
class AccountPlan:
    deleted_with_account: list[Workspace] = field(default_factory=list)  # only member: goes with the account
    blocking: list[Workspace] = field(default_factory=list)              # only owner, others are members
    leaving: list[tuple[Workspace, str]] = field(default_factory=list)   # stays; they just leave it

    @property
    def can_delete(self) -> bool:
        return not self.blocking


def account_plan(db: Session, user: User) -> AccountPlan:
    plan = AccountPlan()
    for ws, role in auth.all_workspaces_for(db, user):
        members = db.scalar(select(func.count()).select_from(WorkspaceMember)  # service accounts don't count
                            .join(User, User.id == WorkspaceMember.user_id)
                            .where(WorkspaceMember.workspace_id == ws.id, User.service_workspace_id.is_(None))) or 0
        if members <= 1:
            plan.deleted_with_account.append(ws)
        elif role == "owner" and auth.owner_count(db, ws.id) <= 1:
            plan.blocking.append(ws)
        else:
            plan.leaving.append((ws, role))
    return plan


def renewing_plans(db: Session, user: User) -> list[BillingSubscription]:
    """Hosted plans only: subscriptions this person pays for that Polar will charge again."""
    if not billing.enabled():
        return []
    return [s for s in db.scalars(select(BillingSubscription).where(BillingSubscription.user_id == user.id))
            if billing.subscription_pays(s) and not s.cancel_at_period_end]


def delete_account(db: Session, user: User, *, request: Request | None = None) -> AccountPlan:
    """Delete ``user``. Raises ValueError if a workspace still depends on them. The caller commits."""
    plan = account_plan(db, user)
    if renewing := renewing_plans(db, user):
        raise ValueError(f"You pay for {len(renewing)} plan{'s' if len(renewing) != 1 else ''} that will keep renewing. "
                         "Cancel under Billing (Manage billing) in each workspace first, so you aren't charged "
                         "after your account is gone.")
    if not plan.can_delete:
        names = ", ".join(ws.name for ws in plan.blocking)
        raise ValueError(f"You are the only owner of {names}, which other people use. Make someone else owner "
                         "there, or delete the workspace, before deleting your account.")
    for ws in plan.deleted_with_account:
        delete_workspace(db, ws, request=request, actor=user, reason="account deleted")
    for ws, role in plan.leaving:  # so each workspace's owners see why the member is gone
        audit.record(db, "account.deleted", request=request, actor=user, workspace_id=ws.id, target=user.email,
                     role=role)
    audit.record(db, "account.deleted", request=request, actor=user, target=user.email,
                 workspaces_deleted=len(plan.deleted_with_account) or None)
    db.execute(delete(WorkspaceInvite).where(or_(WorkspaceInvite.accepted_by == user.id,
                                                 func.lower(WorkspaceInvite.email) == user.email.lower())))
    db.execute(delete(User).where(User.id == user.id))  # sessions, tokens, memberships cascade
    return plan

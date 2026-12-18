"""Service accounts (master plan step 80): non-person members of one workspace, for other systems.

A service account is a ``users`` row with ``service_workspace_id`` set (migration 0052). It has a name, an editor or
viewer role in that one workspace, and API tokens its owners make for it. It has no password (a CHECK keeps it that
way), so it can never sign in to the web app; ``auth.start_session`` and ``auth.user_for_session`` refuse it too. It
can't join another workspace or become an owner (``auth.add_member``), its made-up ``@service.invalid`` address never
gets email (``mail.allowed``), and it goes when its workspace is deleted.

Owners manage them at /w/{slug}/service-accounts. Making one, or a token for one, is the Business plan feature
``service_accounts``; changing a role, revoking a token or removing one always works. Not exported (app/export.py):
tokens are secrets, and a new server needs new ones.
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth
from app.models import ApiToken, User, Workspace, WorkspaceMember

FEATURE = "service_accounts"
DOMAIN = "service.invalid"
ROLES = ("editor", "viewer")
MAX_PER_WORKSPACE = 20


def for_workspace(db: Session, workspace_id: uuid.UUID) -> list[tuple[User, str]]:
    return list(db.execute(select(User, WorkspaceMember.role)
                           .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == workspace_id,
                                  User.service_workspace_id == workspace_id)
                           .order_by(User.created_at)).all())


def tokens(db: Session, user_ids) -> dict[uuid.UUID, list[ApiToken]]:
    out: dict[uuid.UUID, list[ApiToken]] = {}
    ids = list(user_ids)
    for t in db.scalars(select(ApiToken).where(ApiToken.user_id.in_(ids)).order_by(ApiToken.created_at)) if ids else ():
        out.setdefault(t.user_id, []).append(t)
    return out


def get(db: Session, ws: Workspace, user_id) -> User:
    u = db.get(User, user_id)
    if u is None or u.service_workspace_id != ws.id:
        raise HTTPException(404, "service account not found")
    return u


def create(db: Session, ws: Workspace, name: str, role: str) -> User:
    """A new service account in ``ws``. ValueError says what's wrong. The caller audits and commits."""
    name = " ".join((name or "").split())[:100]
    if not name:
        raise ValueError("Give the service account a name, like “Data warehouse sync”.")
    if role not in ROLES:
        raise ValueError("A service account can be an editor or a viewer.")
    if len(for_workspace(db, ws.id)) >= MAX_PER_WORKSPACE:
        raise ValueError(f"A workspace can have up to {MAX_PER_WORKSPACE} service accounts.")
    from app import billing
    if problem := billing.member_limit_problem(db, ws, role=role):
        raise ValueError(problem)
    u = User(email=f"svc-{uuid.uuid4().hex}@{DOMAIN}", name=name, password_hash=None, service_workspace_id=ws.id)
    db.add(u)
    db.flush()
    auth.add_member(db, ws.id, u.id, role)
    return u


def set_role(db: Session, ws: Workspace, u: User, role: str) -> str:
    """The old role. ValueError if ``role`` isn't editor or viewer."""
    if role not in ROLES:
        raise ValueError("A service account can be an editor or a viewer.")
    m = db.get(WorkspaceMember, (ws.id, u.id))
    old = m.role
    m.role, m.paused_role = role, None
    return old

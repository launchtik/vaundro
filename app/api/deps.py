"""Dependencies for the JSON API: who is asking, and may they use this workspace/project.

Reads (GET) need the viewer role, writes need editor; routes that need more call
``require_role``. API tokens with scope "read" can only make GET requests.
"""
import uuid

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import auth, billing
from app.db import get_session
from app.models import Project, User, Workspace

SessionDep = Depends(get_session)


def current_user(request: Request, db: Session = SessionDep) -> User:
    user = auth.resolve(request, db)
    if user is None:
        raise HTTPException(401, "log in or send an API token (Authorization: Bearer vd_...)",
                            headers={"WWW-Authenticate": "Bearer"})
    request.state.user = user  # for app.audit.record
    db.info["actor_id"] = user.id  # who saved a report or decision version (app/versions.py)
    if auth.must_confirm_email(user):
        raise HTTPException(403, "confirm your email address first: open the link in the email we sent you")
    if request.method not in auth.SAFE_METHODS and request.state.token_scope == "read":
        raise HTTPException(403, "this API token is read-only; create a write token to make changes")
    return user


UserDep = Depends(current_user)


def _need(request: Request) -> str:
    return "viewer" if request.method in auth.SAFE_METHODS else "editor"


def get_workspace(workspace_id: uuid.UUID, request: Request, user: User = UserDep, db: Session = SessionDep) -> Workspace:
    """The workspace, for a member. On a hosted server, writes are refused (402) while the
    workspace is read-only because of its plan."""
    request.state.role = auth.check_role(db, user, workspace_id, _need(request))
    ws = db.get(Workspace, workspace_id)
    if _need(request) == "editor":
        billing.check_writable(db, ws)
    return ws


def get_workspace_owner_action(workspace_id: uuid.UUID, request: Request, user: User = UserDep,
                               db: Session = SessionDep) -> Workspace:
    """Like get_workspace, for owner-only changes (AI key, deleting the workspace) that stay allowed
    while the workspace is read-only because of its plan. The route still calls require_role(owner)."""
    request.state.role = auth.check_role(db, user, workspace_id, _need(request))
    return db.get(Workspace, workspace_id)


def get_project(project_id: uuid.UUID, request: Request, user: User = UserDep, db: Session = SessionDep) -> Project:
    project, request.state.role = auth.project_workspace_role(db, user, project_id, _need(request),
                                                              auth.area_for(request.url.path, request.method))
    if _need(request) == "editor":
        billing.check_writable(db, db.get(Workspace, project.workspace_id))
    return project


def require_role(request: Request, need: str) -> None:
    role = getattr(request.state, "role", None)
    if not auth.has_role(role, need):
        raise HTTPException(403, f"this needs the {need} role in the workspace (you are {role})")

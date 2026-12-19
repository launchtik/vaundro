"""Project roles and custom roles (master plan step 74). The access rules are in app/auth.py (project_role).

Owners only. ``/p/{id}/roles``: a member's role (viewer or editor) on one project, from the project's Access
section. ``/w/{slug}/roles``: a workspace's custom roles (Business), given to members on the Members page.
Plan features ``project_permissions`` (Team+) and ``custom_roles`` (Business). Narrowing never needs the plan:
a project role that lowers someone, taking a project role off and deleting a custom role always work.
"""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, auth, billing
from app.api.deps import SessionDep
from app.models import CustomRole, Project, ProjectRole, User, Workspace, WorkspaceMember
from app.web import WebUser, _project, _redirect, _uuid_or_none, _ws

router = APIRouter(include_in_schema=False)

BUILT_IN = {"owner", "editor", "viewer"}


def custom_roles(db: Session, ws_id: uuid.UUID) -> list[CustomRole]:
    return list(db.scalars(select(CustomRole).where(CustomRole.workspace_id == ws_id).order_by(func.lower(CustomRole.name))))


def not_applied(db: Session, ws: Workspace, st=None, features=("project_permissions", "custom_roles")) -> list[str]:
    """For owners: what the workspace's plan leaves unapplied, one sentence each (empty when everything applies)."""
    out = []
    if "project_permissions" in features and not billing.allows(db, ws, "project_permissions", st):
        n = db.scalar(select(func.count()).select_from(ProjectRole)
                      .join(Project, Project.id == ProjectRole.project_id)
                      .join(WorkspaceMember, (WorkspaceMember.workspace_id == Project.workspace_id)
                            & (WorkspaceMember.user_id == ProjectRole.user_id))
                      .where(Project.workspace_id == ws.id, ProjectRole.role == "editor",
                             WorkspaceMember.role == "viewer")) or 0
        if n:
            out.append(f"{n} project role{'s' if n != 1 else ''} that make{'' if n != 1 else 's'} a viewer an editor "
                       f"{'are' if n != 1 else 'is'} not applied, so those people are viewers there. "
                       + (billing.feature_problem(db, ws, "project_permissions", st) or ""))
    if "custom_roles" in features and not billing.allows(db, ws, "custom_roles", st):
        n = db.scalar(select(func.count()).select_from(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id, WorkspaceMember.custom_role_id.is_not(None))) or 0
        if n:
            out.append(f"{n} {'people have' if n != 1 else 'person has'} a custom role, which is not applied, so "
                       "they act as viewers. "
                       + (billing.feature_problem(db, ws, "custom_roles", st) or ""))
    return out


def project_roles(db: Session, p: Project, ws: Workspace) -> dict:
    """The project's Access section, for owners: who has a role here and who could get one."""
    set_ = {pr.user_id: pr for pr in db.scalars(select(ProjectRole).where(ProjectRole.project_id == p.id))}
    people = [m for m in db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == ws.id)
                                    .order_by(WorkspaceMember.created_at)) if m.role != "owner"]
    return {"set": [(m, set_[m.user_id]) for m in people if m.user_id in set_], "people": people}


def _plan_state(request: Request):
    return getattr(request.state, "plan_state", None)


# --- one project -------------------------------------------------------------------------------------------

@router.post("/p/{project_id}/roles")
def set_project_role(request: Request, project_id: uuid.UUID, user_id: str = Form(""), role: str = Form(""),
                     user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "owner")
    uid = _uuid_or_none(user_id)
    m = db.get(WorkspaceMember, (ws.id, uid)) if uid else None
    if m is None or m.role == "owner" or role not in ("viewer", "editor"):
        return _redirect(f"/p/{p.id}#roles", "Pick someone who isn't an owner, and viewer or editor.")
    if auth.ROLE_RANK[role] > auth.ROLE_RANK[m.role]:  # raising someone needs the plan; lowering never does
        billing.require(db, ws, "project_permissions", _plan_state(request))
    pr = db.get(ProjectRole, (p.id, m.user_id))
    old = pr.role if pr else None
    if pr is None:
        db.add(ProjectRole(project_id=p.id, user_id=m.user_id, role=role, set_by=user.id))
    else:
        pr.role, pr.set_by = role, user.id
    if old != role:
        audit.record(db, "project.role_set", request=request, actor=user, workspace_id=ws.id, target=m.user.email,
                     project=p.name, project_id=str(p.id), old_role=old or m.role, new_role=role)
    db.commit()
    return _redirect(f"/p/{p.id}#roles", f"{m.user.email} is {role} on this project.")


@router.post("/p/{project_id}/roles/{user_id}/remove")
def remove_project_role(request: Request, project_id: uuid.UUID, user_id: uuid.UUID, user: User = WebUser,
                        db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "owner")
    pr = db.get(ProjectRole, (p.id, user_id))
    if pr is None:
        raise HTTPException(404, "no role on this project")
    who = db.get(User, user_id)
    audit.record(db, "project.role_removed", request=request, actor=user, workspace_id=ws.id,
                 target=who.email if who else None, project=p.name, project_id=str(p.id), old_role=pr.role)
    db.delete(pr)
    db.commit()
    return _redirect(f"/p/{p.id}#roles", f"{who.email if who else 'They'} have their workspace role here again.")


# --- custom roles ------------------------------------------------------------------------------------------

def _role_form(db: Session, ws: Workspace, name: str, permissions: list[str], rid: uuid.UUID | None = None
               ) -> tuple[str, list[str]] | str:
    """The cleaned name and permissions, or why they can't be saved."""
    name = " ".join(name.split())
    if not 1 <= len(name) <= 60:
        return "Give the role a name of up to 60 characters."
    if name.lower() in BUILT_IN:
        return f"“{name}” is already a built-in role. Pick another name."
    same = db.scalar(select(CustomRole.id).where(CustomRole.workspace_id == ws.id,
                                                 func.lower(CustomRole.name) == name.lower()))
    if same is not None and same != rid:
        return f"There is already a role called “{name}”."
    perms = [k for k in auth.PERMISSIONS if k in permissions]
    if not perms:
        return "Tick at least one thing the role can change."
    return name, perms


def _role(db: Session, ws: Workspace, role_id: uuid.UUID) -> CustomRole:
    cr = db.get(CustomRole, role_id)
    if cr is None or cr.workspace_id != ws.id:
        raise HTTPException(404, "role not found")
    return cr


@router.post("/w/{slug}/roles")
def create_role(slug: str, request: Request, name: str = Form(""), permissions: list[str] = Form([]),
                user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    billing.require(db, ws, "custom_roles", _plan_state(request))
    got = _role_form(db, ws, name, permissions)
    if isinstance(got, str):
        return _redirect(f"/w/{slug}/members#roles", got)
    cr = CustomRole(workspace_id=ws.id, name=got[0], permissions=got[1])
    db.add(cr)
    audit.record(db, "custom_role.created", request=request, actor=user, workspace_id=ws.id, target=cr.name,
                 permissions=",".join(cr.permissions))
    db.commit()
    return _redirect(f"/w/{slug}/members#roles", f"Made the role {cr.name}. Give it to someone in the list above.")


@router.post("/w/{slug}/roles/{role_id}")
def edit_role(slug: str, role_id: uuid.UUID, request: Request, name: str = Form(""),
              permissions: list[str] = Form([]), user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    billing.require(db, ws, "custom_roles", _plan_state(request))
    cr = _role(db, ws, role_id)
    got = _role_form(db, ws, name, permissions, cr.id)
    if isinstance(got, str):
        return _redirect(f"/w/{slug}/members#roles", got)
    old = (cr.name, ",".join(cr.permissions))
    cr.name, cr.permissions = got
    if old != (cr.name, ",".join(cr.permissions)):
        audit.record(db, "custom_role.changed", request=request, actor=user, workspace_id=ws.id, target=cr.name,
                     old_name=old[0], old_permissions=old[1], permissions=",".join(cr.permissions))
    db.commit()
    return _redirect(f"/w/{slug}/members#roles", f"Saved the role {cr.name}.")


@router.post("/w/{slug}/roles/{role_id}/delete")
def delete_role(slug: str, role_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    cr = _role(db, ws, role_id)
    n = db.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.custom_role_id == cr.id)) or 0
    audit.record(db, "custom_role.deleted", request=request, actor=user, workspace_id=ws.id, target=cr.name,
                 people=n)
    db.delete(cr)  # its people stay, as viewers (ON DELETE SET NULL)
    db.commit()
    return _redirect(f"/w/{slug}/members#roles",
                     f"Deleted the role {cr.name}." + (f" {n} {'people are' if n != 1 else 'person is'} a viewer now."
                                                       if n else ""))

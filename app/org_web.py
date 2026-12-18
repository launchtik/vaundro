"""/org: the organization admin page for Business plans (master plan step 72, app/org.py, docs/organization.md).

Only the payer of a Business subscription and its organization admins can open it; anyone else gets 404. It shows
workspaces, people, roles and invites, never research.
"""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import auth, org
from app.api.deps import SessionDep
from app.models import User
from app.web import WebUser, _redirect, _render

router = APIRouter(include_in_schema=False)


@router.get("/org", response_class=HTMLResponse)
def org_page(request: Request, user: User = WebUser, db: Session = SessionDep):
    subs = org.manageable(db, user)
    if not subs:
        raise HTTPException(404, "not found")
    return _render(request, "org.html", orgs=[org.overview(db, s) for s in subs], is_payer=org.is_payer,
                   roles=auth.ROLES)


def _done(db: Session, lines: list[str] | str):
    db.commit()
    return _redirect("/org", " ".join(lines) if isinstance(lines, list) else lines)


@router.post("/org/{sub_id}/add")
def add(sub_id: uuid.UUID, request: Request, email: str = Form(""), role: str = Form("editor"),
        ws: list[uuid.UUID] = Form([]), user: User = WebUser, db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    if not ws:
        return _redirect("/org", "Pick at least one workspace.")
    return _done(db, org.add_person(db, request, user, sub, email, ws, role))


@router.post("/org/{sub_id}/role")
def role(sub_id: uuid.UUID, request: Request, ws_id: uuid.UUID = Form(...), user_id: uuid.UUID = Form(...),
         role: str = Form(...), user: User = WebUser, db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    return _done(db, org.change_role(db, request, user, sub, ws_id, user_id, role))


@router.post("/org/{sub_id}/people/{user_id}/remove")
def remove(sub_id: uuid.UUID, user_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    return _done(db, org.remove_everywhere(db, request, user, sub, user_id))


@router.post("/org/{sub_id}/admins")
def add_admin(sub_id: uuid.UUID, request: Request, email: str = Form(""), user: User = WebUser,
              db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    if not org.is_payer(sub, user):
        raise HTTPException(403, "Only the person who pays for the plan can add organization admins.")
    return _done(db, org.add_admin(db, request, user, sub, email))


@router.post("/org/{sub_id}/admins/{user_id}/remove")
def remove_admin(sub_id: uuid.UUID, user_id: uuid.UUID, request: Request, user: User = WebUser,
                 db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    if not org.is_payer(sub, user) and user_id != user.id:  # an admin may step down
        raise HTTPException(403, "Only the person who pays for the plan can remove organization admins.")
    msg = org.remove_admin(db, request, user, sub, user_id)
    db.commit()
    return _redirect("/org" if org.manageable(db, user) else "/account", msg)

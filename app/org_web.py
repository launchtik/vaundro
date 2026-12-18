"""/org: the organization admin page for Business plans (master plan step 72, app/org.py, docs/organization.md).

Only the payer of a Business subscription and its organization admins can open it; anyone else gets 404. It shows
workspaces, people, roles and invites, and at /org/usage what they use of the plan (step 73), never
research.
"""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, auth, org, org_ai, org_templates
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
                   roles=auth.ROLES, ai_policy=lambda s: org_ai.policy(db, s), ai_providers=org_ai.PROVIDERS)


@router.get("/org/usage", response_class=HTMLResponse)
def usage_page(request: Request, user: User = WebUser, db: Session = SessionDep):
    """Hours used and left, per workspace, members, API use, a 6-month history (step 73) and AI calls this
    month (step 79). Numbers only."""
    subs = org.manageable(db, user)
    if not subs:
        raise HTTPException(404, "not found")
    from app.billing.usage import fmt_hours
    since = org_ai.month_start()
    rows = []
    for s in subs:
        u = org.usage(db, s)
        counts = org_ai.usage(db, [w.ws.id for w in u.workspaces], since)
        rows.append((u, [(w.ws, counts[w.ws.id]) for w in u.workspaces]))
    return _render(request, "org_usage.html", orgs=rows, kinds=org_ai.KINDS, since=since, fmt_hours=fmt_hours)


@router.post("/org/{sub_id}/ai")
def save_ai_policy(sub_id: uuid.UUID, request: Request, providers: list[str] = Form([]), servers: str = Form(""),
                   instructions: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    try:
        changes = org_ai.save(db, sub, user, providers, servers, instructions)
    except org_ai.PolicyError as e:
        return _redirect("/org", str(e))
    if not changes:
        return _redirect("/org", "AI policy saved. Nothing changed.")
    for ws in org.workspaces(db, sub):
        audit.record(db, "org_ai_policy.changed", request=request, actor=user, workspace_id=ws.id, changes=changes)
    return _done(db, "AI policy saved.")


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


# --- organization templates (master plan step 76, app/org_templates.py) ------------------------------------------

@router.get("/org/templates", response_class=HTMLResponse)
def templates_page(request: Request, user: User = WebUser, db: Session = SessionDep):
    subs = [s for s in org.manageable(db, user) if org_templates.available(s)]
    if not subs:
        raise HTTPException(404, "not found")
    return _render(request, "org_templates.html", orgs=[
        (s, org.workspaces(db, s), org_templates.for_org(db, s)) for s in subs])


def _back(db: Session, line: str):
    db.commit()
    return _redirect("/org/templates", line)


@router.post("/org/{sub_id}/templates")
def save_template(sub_id: uuid.UUID, request: Request, ws_id: uuid.UUID = Form(...), name: str = Form(""),
                  description: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    sub = org_templates.get(db, user, sub_id)
    return _back(db, org_templates.save(db, request, user, sub, ws_id, name, description))


@router.post("/org/{sub_id}/templates/{tid}/apply")
def apply_template(sub_id: uuid.UUID, tid: uuid.UUID, request: Request, ws_id: uuid.UUID = Form(...),
                   project: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    sub = org_templates.get(db, user, sub_id)
    return _back(db, org_templates.apply(db, request, user, sub, tid, ws_id, project))


@router.post("/org/{sub_id}/templates/{tid}/delete")
def delete_template(sub_id: uuid.UUID, tid: uuid.UUID, request: Request, user: User = WebUser,
                    db: Session = SessionDep):
    sub = org_templates.get(db, user, sub_id)
    return _back(db, org_templates.delete(db, request, user, sub, tid))

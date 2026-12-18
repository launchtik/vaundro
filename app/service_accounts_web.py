"""Owners' service account page (app/service_accounts.py): /w/{slug}/service-accounts. Not in the demo."""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, auth, billing, service_accounts as sa
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import ApiToken, User, Workspace
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)


def _owner_ws(request: Request, db: Session, slug: str) -> Workspace:
    if get_settings().demo_mode:
        raise HTTPException(404, "not found")
    return _ws(request, db, slug, "owner")


def _here(ws: Workspace) -> str:
    return f"/w/{ws.slug}/service-accounts"


@router.get("/w/{slug}/service-accounts", response_class=HTMLResponse)
def page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    st = getattr(request.state, "plan_state", None)
    accounts = sa.for_workspace(db, ws.id)
    new = None
    if (once := request.cookies.get(auth.ONCE_COOKIE)) and ":" in once:
        tid, _, raw = once.partition(":")
        try:
            tok = db.get(ApiToken, uuid.UUID(tid))
        except ValueError:
            tok = None
        if tok is not None and tok.token_hash == auth.sha256(raw) and any(u.id == tok.user_id for u, _ in accounts):
            new = {"token": raw, "name": tok.name}
    resp = _render(request, "service_accounts.html", ws=ws, accounts=accounts,
                   tokens=sa.tokens(db, [u.id for u, _ in accounts]), roles=sa.ROLES, new=new,
                   allowed=billing.allows(db, ws, sa.FEATURE, st), problem=billing.feature_problem(db, ws, sa.FEATURE, st),
                   max_accounts=sa.MAX_PER_WORKSPACE)
    auth.take_once_cookie(request, resp, _here(ws))
    return resp


@router.post("/w/{slug}/service-accounts")
def add(slug: str, request: Request, name: str = Form(""), role: str = Form("viewer"), user: User = WebUser,
        db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    billing.require(db, ws, sa.FEATURE, getattr(request.state, "plan_state", None))
    try:
        u = sa.create(db, ws, name, role)
    except ValueError as e:
        return _redirect(_here(ws), str(e))
    audit.record(db, "service_account.created", request=request, actor=user, workspace_id=ws.id, target=u.name,
                 role=role)
    db.commit()
    return _redirect(_here(ws), f"Added the service account “{u.name}”. Make a token for it below.")


@router.post("/w/{slug}/service-accounts/{account_id}/role")
def change_role(slug: str, account_id: uuid.UUID, request: Request, role: str = Form(...), user: User = WebUser,
                db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    u = sa.get(db, ws, account_id)
    if role == "editor" and auth.member_role(db, u, ws.id) != "editor" and (
            problem := billing.member_limit_problem(db, ws, role=role)):
        return _redirect(_here(ws), problem)
    try:
        old = sa.set_role(db, ws, u, role)
    except ValueError as e:
        return _redirect(_here(ws), str(e))
    if old != role:
        audit.record(db, "member.role_changed", request=request, actor=user, workspace_id=ws.id, target=u.name,
                     old_role=old, new_role=role, service_account="yes")
    db.commit()
    return _redirect(_here(ws), f"“{u.name}” is now {role}.")


@router.post("/w/{slug}/service-accounts/{account_id}/tokens")
def new_token(slug: str, account_id: uuid.UUID, request: Request, name: str = Form(""), scope: str = Form("read"),
              user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    billing.require(db, ws, sa.FEATURE, getattr(request.state, "plan_state", None))
    u = sa.get(db, ws, account_id)
    tok, raw = auth.create_token(db, u, name or "API token", scope if scope in ("read", "write") else "read")
    audit.record(db, "token.created", request=request, actor=user, workspace_id=ws.id, target=tok.name,
                 scope=tok.scope, prefix=tok.prefix, service_account=u.name)
    db.commit()
    resp = _redirect(_here(ws))
    auth.set_once_cookie(resp, request, _here(ws), f"{tok.id}:{raw}")
    return resp


@router.post("/w/{slug}/service-accounts/{account_id}/tokens/{token_id}/revoke")
def revoke_token(slug: str, account_id: uuid.UUID, token_id: uuid.UUID, request: Request, user: User = WebUser,
                 db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    u = sa.get(db, ws, account_id)
    tok = db.get(ApiToken, token_id)
    if tok is None or tok.user_id != u.id:
        raise HTTPException(404, "token not found")
    db.delete(tok)
    audit.record(db, "token.revoked", request=request, actor=user, workspace_id=ws.id, target=tok.name,
                 scope=tok.scope, prefix=tok.prefix, service_account=u.name)
    db.commit()
    return _redirect(_here(ws), f"Revoked “{tok.name}”. Anything using it stops working now.")


@router.post("/w/{slug}/service-accounts/{account_id}/delete")
def remove(slug: str, account_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    u = sa.get(db, ws, account_id)
    name = u.name
    audit.record(db, "service_account.deleted", request=request, actor=user, workspace_id=ws.id, target=name)
    db.delete(u)  # its membership and tokens go with it (foreign keys)
    db.commit()
    return _redirect(_here(ws), f"Removed “{name}” and its tokens.")

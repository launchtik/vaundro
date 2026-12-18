"""/org/tokens: every API token of everyone in the workspaces a Business plan covers, with revoke (master plan step 80,
docs/organization.md). Same access as /org (app/org.py): the payer and organization admins; anyone else gets 404."""
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, org
from app.api.deps import SessionDep
from app.models import ApiToken, User, WorkspaceMember
from app.web import WebUser, _redirect, _render

router = APIRouter(include_in_schema=False)


def _tokens(db: Session, ws_ids: list[uuid.UUID]) -> list[tuple[ApiToken, User]]:
    """(token, its account) for everyone who is a member of one of ``ws_ids``."""
    if not ws_ids:
        return []
    people = select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id.in_(ws_ids))
    return list(db.execute(select(ApiToken, User).join(User, User.id == ApiToken.user_id)
                           .where(ApiToken.user_id.in_(people)).order_by(User.email, ApiToken.created_at)).tuples())


@router.get("/org/tokens", response_class=HTMLResponse)
def tokens_page(request: Request, user: User = WebUser, db: Session = SessionDep):
    subs = org.manageable(db, user)
    if not subs:
        raise HTTPException(404, "not found")
    rows = []
    for s in subs:
        wss = org.workspaces(db, s)
        names = {w.id: w for w in wss}
        roles = {}
        for m in db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id.in_(list(names)))) if names else []:
            roles.setdefault(m.user_id, []).append((names[m.workspace_id], m.role))
        rows.append((s, _tokens(db, list(names)), roles))
    return _render(request, "org_tokens.html", orgs=rows)


@router.post("/org/{sub_id}/tokens/{token_id}/revoke")
def revoke(sub_id: uuid.UUID, token_id: uuid.UUID, request: Request, user: User = WebUser,
           db: Session = SessionDep):
    sub = org.get(db, user, sub_id)
    ws_ids = [w.id for w in org.workspaces(db, sub)]
    tok, owner = next(((t, u) for t, u in _tokens(db, ws_ids) if t.id == token_id), (None, None))
    if tok is None:
        raise HTTPException(404, "token not found")
    touched = db.scalars(select(WorkspaceMember.workspace_id).where(
        WorkspaceMember.user_id == owner.id, WorkspaceMember.workspace_id.in_(ws_ids))).all()
    for ws_id in touched:  # each workspace the token could reach keeps a record
        audit.record(db, "token.revoked", request=request, actor=user, workspace_id=ws_id, target=tok.name,
                     scope=tok.scope, prefix=tok.prefix, owner=owner.email, via="organization admin")
    db.delete(tok)
    db.commit()
    return _redirect("/org/tokens", f"Token {tok.prefix}… of {owner.display_name} revoked. It stopped working at once.")

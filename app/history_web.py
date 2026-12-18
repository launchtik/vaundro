"""Version history pages for reports and decision notes (app/versions.py).

Anyone who can see the project can read an item's earlier versions; editors restore one. Both are the
"version_history" plan feature (Team and Business on the hosted service, everything when self-hosted). Without it
the page says which plan has it; versions are still being kept, so they are there after a change of plan.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, billing, decisions, reports, versions
from app.api.deps import SessionDep
from app.models import Project, User, Workspace
from app.web import WebUser, _project, _redirect, _render

router = APIRouter(include_in_schema=False)

KINDS = {"r": "report", "d": "decision"}
NOUNS = {"report": "report", "decision": "decision note"}


def _item(db: Session, kind: str, p: Project, item_id: uuid.UUID):
    item = (reports.get if kind == "report" else decisions.get)(db, p.id, item_id)
    if item is None:
        raise HTTPException(404, f"{NOUNS[kind]} not found")
    return item


def _kind(k: str) -> str:
    if k not in KINDS:
        raise HTTPException(404)
    return KINDS[k]


def _allowed(request: Request, db: Session, ws: Workspace) -> bool:
    return billing.allows(db, ws, versions.FEATURE, getattr(request.state, "plan_state", None))


@router.get("/p/{project_id}/{k}/{item_id}/history", response_class=HTMLResponse)
def history_page(project_id: uuid.UUID, k: str, item_id: uuid.UUID, request: Request, user: User = WebUser,
                 db: Session = SessionDep):
    kind = _kind(k)
    p, ws = _project(request, db, project_id, "viewer")
    item = _item(db, kind, p, item_id)
    allowed = _allowed(request, db, ws)
    rows = versions.history(db, kind, item.id) if allowed else []
    return _render(request, "versions.html", ws=ws, project=p, item=item, kind=kind, k=k, noun=NOUNS[kind],
                   rows=rows, allowed=allowed, base=f"/p/{p.id}/{k}/{item.id}")


@router.get("/p/{project_id}/{k}/{item_id}/history/{version_id}", response_class=HTMLResponse)
def version_page(project_id: uuid.UUID, k: str, item_id: uuid.UUID, version_id: uuid.UUID, request: Request,
                 user: User = WebUser, db: Session = SessionDep):
    kind = _kind(k)
    p, ws = _project(request, db, project_id, "viewer")
    item = _item(db, kind, p, item_id)
    billing.require(db, ws, versions.FEATURE, getattr(request.state, "plan_state", None))
    rows = versions.history(db, kind, item.id)
    row = next((r for r in rows if r.v.id == version_id), None)
    if row is None:
        raise HTTPException(404, "version not found")
    return _render(request, "version.html", ws=ws, project=p, item=item, kind=kind, k=k, noun=NOUNS[kind],
                   row=row, snap=row.v.snapshot, base=f"/p/{p.id}/{k}/{item.id}")


@router.post("/p/{project_id}/{k}/{item_id}/history/{version_id}/restore")
def version_restore(project_id: uuid.UUID, k: str, item_id: uuid.UUID, version_id: uuid.UUID, request: Request,
                    user: User = WebUser, db: Session = SessionDep):
    kind = _kind(k)
    p, ws = _project(request, db, project_id, "editor")
    item = _item(db, kind, p, item_id)
    billing.require(db, ws, versions.FEATURE, getattr(request.state, "plan_state", None))
    try:
        v = versions.get(db, kind, item.id, version_id)
    except LookupError:
        raise HTTPException(404, "version not found") from None
    versions.restore(db, kind, item, v, user)
    audit.record(db, f"{kind}.version_restored", request=request, actor=user, workspace_id=ws.id, target=item.title,
                 version_saved_at=v.saved_at.isoformat())
    db.commit()
    when = v.saved_at.strftime("%-d %b %Y, %H:%M")
    return _redirect(f"/p/{p.id}/{k}/{item.id}",
                     f"Restored the version saved {when}. The version before it is kept in the history.")

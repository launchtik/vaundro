"""Version history pages for reports, decision notes, interviews and tags (app/versions.py).

Anyone who can see the project (for a tag: the workspace, and the tag's project if it has one) can read an item's
earlier versions; editors restore one. Opening an interview's earlier version shows its text, so it is recorded in
the transcript access log like opening the interview itself. A tag's history counts and restores only highlights in
projects the reader can see. Both are the
"version_history" plan feature (Team and Business on the hosted service, everything when self-hosted). Without it
the page says which plan has it; versions are still being kept, so they are there after a change of plan.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import access_log, audit, auth, billing, decisions, reports, versions
from app.api.deps import SessionDep
from app.models import Highlight, Project, User, Workspace
from app.web import WebUser, _hidden, _project, _redirect, _render, _tag, _transcript, _ws

router = APIRouter(include_in_schema=False)

KINDS = {"r": "report", "d": "decision", "t": "transcript"}
NOUNS = {"report": "report", "decision": "decision note", "transcript": "interview", "tag": "tag"}


def _item(db: Session, kind: str, p: Project, item_id: uuid.UUID):
    if kind == "transcript":
        return _transcript(db, p, item_id)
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
    if kind == "transcript":
        access_log.record_request_view(db, request, item, ws.id)
        db.commit()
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
    placed = versions.restore(db, kind, item, v, user)
    audit.record(db, f"{kind}.version_restored", request=request, actor=user, workspace_id=ws.id, target=item.title,
                 version_saved_at=v.saved_at.isoformat())
    db.commit()
    when = v.saved_at.strftime("%-d %b %Y, %H:%M")
    more = f" {placed.sentence()}" if placed is not None and placed.sentence() else ""
    return _redirect(f"/p/{p.id}/{k}/{item.id}",
                     f"Restored the version saved {when}. The version before it is kept in the history.{more}")


# --- tags (workspace-wide or one project's) ---------------------------------------------------------------------

def _visible(request: Request, db: Session, ws: Workspace) -> set[uuid.UUID]:
    hidden = set(_hidden(request, db, ws))
    return {i for i in db.scalars(select(Project.id).where(Project.workspace_id == ws.id)) if i not in hidden}


def _visible_str(request: Request, db: Session, ws: Workspace) -> set[str]:
    return {str(i) for i in _visible(request, db, ws)}


@router.get("/w/{slug}/tags/{tag_id}/history", response_class=HTMLResponse)
def tag_history(slug: str, tag_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    tag = _tag(request, db, ws, tag_id)
    allowed = _allowed(request, db, ws)
    rows = versions.history(db, "tag", tag.id, _visible_str(request, db, ws)) if allowed else []
    project = db.get(Project, tag.project_id) if tag.project_id else None
    return _render(request, "tag_versions.html", ws=ws, tag=tag, project=project, rows=rows, allowed=allowed,
                   base=f"/w/{ws.slug}/tags/{tag.id}")


@router.get("/w/{slug}/tags/{tag_id}/history/{version_id}", response_class=HTMLResponse)
def tag_version(slug: str, tag_id: uuid.UUID, version_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    tag = _tag(request, db, ws, tag_id)
    billing.require(db, ws, versions.FEATURE, getattr(request.state, "plan_state", None))
    visible = _visible_str(request, db, ws)
    row = next((r for r in versions.history(db, "tag", tag.id, visible) if r.v.id == version_id), None)
    if row is None:
        raise HTTPException(404, "version not found")
    ids = [r["id"] for r in row.v.snapshot.get("highlights") or [] if r.get("project_id") in visible]
    in_ids = Highlight.id.in_([uuid.UUID(i) for i in ids])
    quotes = db.scalars(select(Highlight).where(in_ids).order_by(Highlight.created_at).limit(50)).all() if ids else []
    still = db.scalar(select(func.count()).select_from(Highlight).where(in_ids)) if ids else 0
    project = db.get(Project, tag.project_id) if tag.project_id else None
    return _render(request, "tag_version.html", ws=ws, tag=tag, project=project, row=row, it=row.v.snapshot.get("item") or {},
                   n_then=len(ids), still=still, quotes=quotes, base=f"/w/{ws.slug}/tags/{tag.id}")


@router.post("/w/{slug}/tags/{tag_id}/history/{version_id}/restore")
def tag_restore(slug: str, tag_id: uuid.UUID, version_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    tag = _tag(request, db, ws, tag_id, "editor")
    billing.require(db, ws, versions.FEATURE, getattr(request.state, "plan_state", None))
    try:
        v = versions.get(db, "tag", tag.id, version_id)
    except LookupError:
        raise HTTPException(404, "version not found") from None
    back = f"/w/{ws.slug}/tags/{tag.id}/history"
    try:
        on, off = versions.restore(db, "tag", tag, v, user, visible=_visible(request, db, ws)
                                   - set(auth.read_only_project_ids(db, user, ws.id)))
        audit.record(db, "tag.version_restored", request=request, actor=user, workspace_id=ws.id, target=tag.name,
                     version_saved_at=v.saved_at.isoformat(), tagged=on, untagged=off)
        db.commit()
    except IntegrityError:
        db.rollback()
        return _redirect(back, "Not restored: another tag in the same place has that version's name now. "
                               "Rename that tag first.")
    when = v.saved_at.strftime("%-d %b %Y, %H:%M")
    what = []
    if on:
        what.append(f"tagged {on} highlight{'s' if on != 1 else ''} again")
    if off:
        what.append(f"took it off {off} highlight{'s' if off != 1 else ''}")
    return _redirect(back, f"Restored the version saved {when}" + (f" and {' and '.join(what)}" if what else "")
                     + ". The version before it is kept in the history.")

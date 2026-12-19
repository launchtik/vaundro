"""The recycle bin page (app/recycle_bin.py): what was deleted from a workspace, to restore or delete for good.

Editors and owners see it; each item only if they could see its project. Restoring and deleting for good both work
while the workspace is read-only because of its plan: the bin keeps deleting what is older than its window whatever
the plan, and the bin isn't in the export, so getting a thing back can't wait for a new plan. Emptying the whole bin
is for owners.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import auth, recycle_bin
from app.api.deps import SessionDep
from app.models import User
from app.web import WebUser, _back, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)


def _editor(request: Request) -> None:
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, "only editors and owners can open the recycle bin")


def _entry(request: Request, db: Session, ws, entry_id: uuid.UUID):
    try:
        return recycle_bin.get(db, ws.id, entry_id, request.state.user, request.state.role)
    except LookupError:
        raise HTTPException(404, "that item is no longer in the recycle bin")


def _where(e: recycle_bin.Entry) -> str | None:
    if e.project_name is None:
        return None
    return f"{e.project_name} (in the bin)" if e.project_in_bin else e.project_name


@router.get("/w/{slug}/bin", response_class=HTMLResponse)
def bin_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    _editor(request)
    items = recycle_bin.entries(db, ws.id, user, request.state.role)
    db.commit()  # what purge_expired() removed
    return _render(request, "bin.html", ws=ws, items=items, where=_where, bin_days=recycle_bin.days(),
                   bin_on=recycle_bin.enabled())


@router.post("/w/{slug}/bin/{entry_id}/restore")
def bin_restore(slug: str, entry_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")  # allowed while the workspace is read-only (see the top of this file)
    _editor(request)
    b = _entry(request, db, ws, entry_id)
    title, kind = b.title, b.kind
    try:
        recycle_bin.restore(db, b, request=request, actor=user)
    except recycle_bin.BinError as e:
        db.rollback()
        return _redirect(f"/w/{slug}/bin", str(e))
    db.commit()
    noun = recycle_bin.KINDS[kind][1]
    target = {"project": f"/p/{b.item_id}", "transcript": f"/p/{b.project_id}/t/{b.item_id}",
              "report": f"/p/{b.project_id}/r/{b.item_id}", "decision": f"/p/{b.project_id}/d/{b.item_id}"}.get(kind)
    msg = f"Restored the {noun} “{title}”."
    return _redirect(_back(request, target or f"/w/{slug}/bin"), msg)  # Undo sends ?next= its own page


@router.post("/w/{slug}/bin/{entry_id}/delete")
def bin_delete(slug: str, entry_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")  # allowed while the workspace is read-only, like other deletes
    _editor(request)
    b = _entry(request, db, ws, entry_id)
    title = b.title
    recycle_bin.delete_forever(db, b, request=request, actor=user)
    db.commit()
    return _redirect(f"/w/{slug}/bin", f"Deleted “{title}” for good.")


@router.post("/w/{slug}/bin/empty")
def bin_empty(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    n = recycle_bin.empty(db, ws.id, request=request, actor=user)
    db.commit()
    return _redirect(f"/w/{slug}/bin", f"Deleted {n} item{'s' if n != 1 else ''} for good." if n
                     else "The recycle bin was already empty.")


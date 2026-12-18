"""Pages for imports (app/imports.py): a project's past imports, one import's report or preview, and undo.

- `GET /p/{id}/imports` every upload and Dovetail import of the project, newest first.
- `GET /p/{id}/imports/{bid}` the report (imported, skipped as duplicates, failed and why, highlights not placed and
  why), or for an upload that waits for a decision, the preview with "Add anyway" boxes on the duplicates.
- `POST /p/{id}/imports/{bid}/confirm` imports the files ticked in the preview; `.../cancel` drops the upload.
- `POST /p/{id}/imports/{bid}/undo` moves what the import added into the recycle bin.

Everyone who can see the project reads the reports; a preview (which still holds the files) and every change need
an editor.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth, imports, recycle_bin
from app.api.deps import SessionDep
from app.models import User
from app.web import WebUser, _project, _redirect, _render

router = APIRouter(include_in_schema=False)


def _editor(request: Request) -> None:
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, f"this needs the editor role in the workspace (you are {request.state.role})")


def _names(db: Session, ids) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: (u.name or u.email) for u in db.scalars(select(User).where(User.id.in_(ids)))}


@router.get("/p/{project_id}/imports", response_class=HTMLResponse)
def import_list(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    batches = imports.for_project(db, p)
    db.commit()
    return _render(request, "imports.html", ws=ws, project=p, batches=batches, summary=imports.summary,
                   people=_names(db, [b.created_by for b in batches]))


@router.get("/p/{project_id}/imports/{batch_id}", response_class=HTMLResponse)
def import_page(project_id: uuid.UUID, batch_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    b = imports.get(db, p, batch_id)
    if b.status == "preview":
        _editor(request)
        items = imports.staged(db, p, b)
        if not items:  # the files were dropped (a day passed)
            imports.cancel(db, b)
            db.commit()
            return _redirect(f"/p/{p.id}", "That upload waited more than a day, so its files were dropped. "
                                           "Upload them again.")
        names = {it.position: it.filename for it in items}
        return _render(request, "import_preview.html", ws=ws, project=p, batch=b, items=items, names=names,
                       length_text=imports.length_text)
    if b.status == "cancelled":
        raise HTTPException(404, "import not found")
    c = imports.contents(db, b)
    alive = {str(t.id) for t in c.transcripts}
    return _render(request, "import_batch.html", ws=ws, project=p, batch=b, report=b.report or {}, contents=c,
                   alive=alive, length_text=imports.length_text, bin_on=recycle_bin.enabled(),
                   bin_days=recycle_bin.days(), people=_names(db, [b.created_by, b.undone_by]))


@router.post("/p/{project_id}/imports/{batch_id}/confirm")
async def import_confirm(project_id: uuid.UUID, batch_id: uuid.UUID, request: Request, user: User = WebUser,
                         db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    b = imports.get(db, p, batch_id)
    if b.status != "preview":
        return _redirect(f"/p/{p.id}/imports/{b.id}")
    form = await request.form()
    include = set()
    for key in form.keys():
        if key.startswith("add_") and key[4:].isdigit():
            include.add(int(key[4:]))
    items = imports.staged(db, p, b)
    report = imports.save(db, p, b, items, include=include)
    n = len(report.get("imported", []))
    if n and not report.get("failed") and len(items) == 1 and items[0].pasted:
        return _redirect(f"/p/{p.id}/t/{report['imported'][0]['id']}", "Added anyway.")
    return _redirect(f"/p/{p.id}/imports/{b.id}", f"Added {n} interview{'s' if n != 1 else ''}." if n
                     else "Nothing was added.")


@router.post("/p/{project_id}/imports/{batch_id}/cancel")
def import_cancel(project_id: uuid.UUID, batch_id: uuid.UUID, request: Request, user: User = WebUser,
                  db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    b = imports.get(db, p, batch_id)
    if b.status == "preview":
        imports.cancel(db, b)
        db.commit()
    return _redirect(f"/p/{p.id}", "Nothing was added.")


@router.post("/p/{project_id}/imports/{batch_id}/undo")
def import_undo(project_id: uuid.UUID, batch_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    b = imports.get(db, p, batch_id)
    try:
        moved = imports.undo(db, p, b, actor=user, request=request)
    except imports.UndoError as e:
        return _redirect(f"/p/{p.id}/imports/{b.id}", str(e))
    db.commit()
    parts = [f"{n} {what if n != 1 else what[:-1]}" for what, n in moved.items() if n]
    where = (f" They're in the recycle bin for {recycle_bin.days()} days." if recycle_bin.enabled()
             else " They were deleted.")
    return _redirect(f"/p/{p.id}/imports/{b.id}",
                     f"Import undone: {', '.join(parts)} taken out.{where if parts else ''}" if parts
                     else "Import undone. Nothing it added was still here.")


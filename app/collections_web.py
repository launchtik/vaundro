"""Shared research collections (app/research_collections.py): pages under /w/{slug}/collections, the "Add to
collection" forms on highlights, and the API.

Everyone in the workspace reads collections; editors and owners make them and add highlights, which needs the
"collections" plan feature. Taking highlights out and deleting a collection never needs it, even in a read-only
workspace.

API (under /api/v1):
- `GET /workspaces/{id}/collections` every collection, with counts from what the caller can see.
- `POST /workspaces/{id}/collections` `{"name": "...", "description": "..."}`.
- `GET /workspaces/{id}/collections/{cid}` the collection and the ids of its highlights the caller can see.
- `POST /workspaces/{id}/collections/{cid}/highlights` `{"highlight_ids": [...]}` adds them.
- `DELETE /workspaces/{id}/collections/{cid}/highlights/{hid}` takes one out; `DELETE /workspaces/{id}/collections/{cid}`.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, auth, billing
from app import research_collections as rc
from app.api.deps import SessionDep, UserDep, get_workspace, get_workspace_owner_action, require_role
from app.models import Collection, Highlight, Project, Tag, User, Workspace
from app.web import WebUser, _back, _hidden, _project, _redirect, _render, _uuid, _ws

router = APIRouter(include_in_schema=False)
api_router = APIRouter(tags=["collections"])


def _st(request: Request):
    return getattr(request.state, "plan_state", None)


def _editor(request: Request) -> None:
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, f"this needs the editor role in the workspace (you are {request.state.role})")


def _get(db: Session, ws: Workspace, collection_id: str) -> Collection:
    c = rc.get(db, ws, _uuid(collection_id))
    if c is None:
        raise HTTPException(404, "collection not found")
    return c


def _here(ws: Workspace, c: Collection | None = None) -> str:
    return f"/w/{ws.slug}/collections" + (f"/{c.id}" if c else "")


def _list_page(request: Request, db: Session, ws: Workspace, **ctx) -> HTMLResponse:
    st = _st(request)
    return _render(request, "collections.html", ws=ws, rows=rc.list_for(db, ws, _hidden(request, db, ws)),
                   allowed=billing.allows(db, ws, rc.FEATURE, st),
                   problem=billing.feature_problem(db, ws, rc.FEATURE, st), **ctx)


@router.get("/w/{slug}/collections", response_class=HTMLResponse)
def collection_list(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _list_page(request, db, _ws(request, db, slug, "viewer"))


@router.post("/w/{slug}/collections", response_class=HTMLResponse)
async def collection_add(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    form = await request.form()
    draft = {"name": str(form.get("name", "")), "description": str(form.get("description", ""))}
    billing.require(db, ws, rc.FEATURE, _st(request))
    try:
        c = rc.create(db, ws, user.id, draft["name"], draft["description"])
    except rc.CollectionError as e:
        return _list_page(request, db, ws, error=str(e), draft=draft)
    audit.record(db, "collection.created", request=request, actor=user, workspace_id=ws.id, target=c.name)
    db.commit()
    return _redirect(_here(ws, c), "Collection made. Add highlights to it from any highlight's “Add to collection” "
                                   "box, or a whole tag at once from the highlights list.")


@router.get("/w/{slug}/collections/{collection_id}", response_class=HTMLResponse)
def collection_page(slug: str, collection_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    c = _get(db, ws, collection_id)
    groups, sp = rc.contents(db, c, _hidden(request, db, ws))
    by = db.get(User, c.created_by) if c.created_by else None
    st = _st(request)
    return _render(request, "collection.html", ws=ws, c=c, groups=groups, spread=sp, made_by=by,
                   n_projects=len(groups), allowed=billing.allows(db, ws, rc.FEATURE, st),
                   problem=billing.feature_problem(db, ws, rc.FEATURE, st),
                   editor=auth.has_role(request.state.role, "editor"))


@router.post("/w/{slug}/collections/{collection_id}/edit", response_class=HTMLResponse)
async def collection_edit(slug: str, collection_id: str, request: Request, user: User = WebUser,
                          db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    c = _get(db, ws, collection_id)
    form = await request.form()
    billing.require(db, ws, rc.FEATURE, _st(request))
    old = c.name
    try:
        changed = rc.rename(db, ws, c, str(form.get("name", "")), str(form.get("description", "")))
    except rc.CollectionError as e:
        return _redirect(_here(ws, c) + "#edit", str(e))
    if not changed:
        return _redirect(_here(ws, c), "Saved. Nothing changed.")
    if old != c.name:
        audit.record(db, "collection.renamed", request=request, actor=user, workspace_id=ws.id, target=c.name, old=old)
    db.commit()
    return _redirect(_here(ws, c), "Collection saved.")


@router.post("/w/{slug}/collections/{collection_id}/delete")
def collection_delete(slug: str, collection_id: str, request: Request, user: User = WebUser,
                      db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")  # always possible, also when the plan has made the workspace read-only
    _editor(request)
    c = _get(db, ws, collection_id)
    audit.record(db, "collection.deleted", request=request, actor=user, workspace_id=ws.id, target=c.name)
    db.delete(c)
    db.commit()
    return _redirect(_here(ws), f"Collection {c.name} deleted. Its highlights are still in their projects.")


@router.post("/w/{slug}/collections/{collection_id}/remove/{highlight_id}")
def collection_remove(slug: str, collection_id: str, highlight_id: str, request: Request, user: User = WebUser,
                      db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    _editor(request)
    c = _get(db, ws, collection_id)
    h = db.get(Highlight, _uuid(highlight_id))
    if h is None or h.project_id in _hidden(request, db, ws):
        raise HTTPException(404, "highlight not found")
    n = rc.remove(db, c, [h.id])
    db.commit()
    return _redirect(_back(request, _here(ws, c)), f"Taken out of {c.name}." if n else None)


# --- adding from highlights ---------------------------------------------------------------------------------

def _collect(request: Request, db: Session, ws: Workspace, user: User, name: str,
             ids: list[uuid.UUID]) -> tuple[Collection, int, bool]:
    """Add ``ids`` to the collection called ``name``, making it if there is none. Returns (collection, added, made)."""
    if not auth.workspace_editor(db, user, ws.id):  # an editor of this project only: collections are the workspace's
        raise HTTPException(403, "collections need the editor role in the workspace")
    billing.require(db, ws, rc.FEATURE, _st(request))
    name = rc.clean_name(name)
    c, made = rc.by_name(db, ws, name), False
    if c is None:
        c, made = rc.create(db, ws, user.id, name), True
        audit.record(db, "collection.created", request=request, actor=user, workspace_id=ws.id, target=c.name)
    return c, rc.add(db, ws, c, ids, user.id, _hidden(request, db, ws)), made


def _added_msg(c: Collection, added: int, asked: int, made: bool) -> str:
    if not asked:
        return "There were no highlights to add."
    if not added:
        return f"Already in {c.name}." if asked == 1 else f"All {asked} were already in {c.name}."
    what = "Added" if asked == 1 else f"Added {added} highlight{'s' if added != 1 else ''}"
    rest = f" ({asked - added} already there)" if asked > added else ""
    return f"{what} to {'a new collection, ' if made else ''}{c.name}{rest}."


@router.post("/p/{project_id}/h/{highlight_id}/collect")
async def highlight_collect(project_id: uuid.UUID, highlight_id: uuid.UUID, request: Request, user: User = WebUser,
                            db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id != p.id:
        raise HTTPException(404, "highlight not found")
    form = await request.form()
    back = _back(request, f"/p/{p.id}/h/{h.id}")
    try:
        c, added, made = _collect(request, db, ws, user, str(form.get("name", "")), [h.id])
    except rc.CollectionError as e:
        return _redirect(back, str(e))
    db.commit()
    return _redirect(back, _added_msg(c, added, 1, made))


def _ids_of(db: Session, q) -> list[uuid.UUID]:
    ids = list(db.scalars(q.with_only_columns(Highlight.id).order_by(Highlight.created_at).limit(rc.MAX_ADD + 1)))
    if len(ids) > rc.MAX_ADD:
        raise rc.CollectionError(f"That's more than {rc.MAX_ADD} highlights. Filter to a smaller set, or add them "
                                 "in parts.")
    return ids


@router.post("/p/{project_id}/highlights/collect")
async def project_highlights_collect(project_id: uuid.UUID, request: Request, user: User = WebUser,
                                     db: Session = SessionDep):
    """Every highlight the project's highlights page shows with its tag filter (the "Add all to a collection" box)."""
    p, ws = _project(request, db, project_id, "editor")
    form = await request.form()
    tag, untagged = str(form.get("tag", "")), form.get("untagged") == "1"
    back = f"/p/{p.id}/highlights" + (f"?tag={tag}" if tag else "?untagged=1" if untagged else "")
    q = select(Highlight).where(Highlight.project_id == p.id)
    if tag:
        t = db.get(Tag, _uuid(tag))
        if t is None or t.workspace_id != ws.id:
            raise HTTPException(404, "tag not found")
        q = q.where(Highlight.tags.any(Tag.id == t.id))
    elif untagged:
        q = q.where(~Highlight.tags.any())
    try:
        ids = _ids_of(db, q)
        c, added, made = _collect(request, db, ws, user, str(form.get("name", "")), ids)
    except rc.CollectionError as e:
        return _redirect(back, str(e))
    db.commit()
    return _redirect(back, _added_msg(c, added, len(ids), made))


@router.post("/w/{slug}/highlights/collect")
async def workspace_highlights_collect(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Every highlight with a shared tag, across the projects the person can see."""
    ws = _ws(request, db, slug, "editor")
    form = await request.form()
    tag = db.get(Tag, _uuid(str(form.get("tag", ""))))
    hidden = _hidden(request, db, ws)
    if tag is None or tag.workspace_id != ws.id or tag.project_id in hidden:
        raise HTTPException(404, "tag not found")
    back = f"/w/{ws.slug}/highlights?tag={tag.id}"
    q = (select(Highlight).join(Project).where(Project.workspace_id == ws.id, Highlight.tags.any(Tag.id == tag.id)))
    if hidden:
        q = q.where(Project.id.notin_(hidden))
    try:
        ids = _ids_of(db, q)
        c, added, made = _collect(request, db, ws, user, str(form.get("name", "")), ids)
    except rc.CollectionError as e:
        return _redirect(back, str(e))
    db.commit()
    return _redirect(back, _added_msg(c, added, len(ids), made))


def picker(request: Request, db: Session, ws: Workspace) -> dict:
    """Template context for the "Add to collection" boxes on highlight pages (`collections_ctx`)."""
    st = _st(request)
    return {"on": auth.has_role(getattr(request.state, "role", None), "editor")
                  and auth.workspace_editor(db, request.state.user, ws.id)
                  and billing.allows(db, ws, rc.FEATURE, st) and (st is None or st.writable),
            "names": [c.name for c in rc.names(db, ws)]}


# --- API -------------------------------------------------------------------------------------------------

class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=rc.MAX_NAME)
    description: str | None = Field(None, max_length=rc.MAX_DESCRIPTION)


class CollectionOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime
    highlights: int = 0
    interviews: int = 0
    participants: int = 0


class CollectionDetail(CollectionOut):
    highlight_ids: list[uuid.UUID] = []


class AddIn(BaseModel):
    highlight_ids: list[uuid.UUID] = Field(min_length=1, max_length=rc.MAX_ADD)


def _out(c: Collection, sp=None, **extra) -> dict:
    d = {"id": c.id, "name": c.name, "description": c.description, "created_at": c.created_at,
         "updated_at": c.updated_at, **extra}
    if sp is not None:
        d |= {"highlights": sp.highlights, "interviews": sp.interviews, "participants": sp.participants}
    return d


def _api_get(db: Session, ws: Workspace, collection_id: uuid.UUID) -> Collection:
    c = rc.get(db, ws, collection_id)
    if c is None:
        raise HTTPException(404, "collection not found")
    return c


def _api_hidden(db: Session, user: User, ws: Workspace):
    return auth.hidden_project_ids(db, user, [ws.id])


@api_router.get("/workspaces/{workspace_id}/collections", response_model=list[CollectionOut])
def api_list(ws: Workspace = Depends(get_workspace), user: User = UserDep, db: Session = SessionDep):
    """Collections in the workspace, most recently changed first. Counts cover only highlights you can see."""
    return [_out(s.collection, s.spread) for s in rc.list_for(db, ws, _api_hidden(db, user, ws))]


@api_router.post("/workspaces/{workspace_id}/collections", response_model=CollectionOut, status_code=201)
def api_create(body: CollectionIn, request: Request, ws: Workspace = Depends(get_workspace), user: User = UserDep,
               db: Session = SessionDep):
    billing.require(db, ws, rc.FEATURE)
    try:
        c = rc.create(db, ws, user.id, body.name, body.description)
    except rc.CollectionError as e:
        raise HTTPException(422, str(e))
    audit.record(db, "collection.created", request=request, actor=user, workspace_id=ws.id, target=c.name)
    db.commit()
    return _out(c)


@api_router.get("/workspaces/{workspace_id}/collections/{collection_id}", response_model=CollectionDetail)
def api_get(collection_id: uuid.UUID, ws: Workspace = Depends(get_workspace), user: User = UserDep,
            db: Session = SessionDep):
    c = _api_get(db, ws, collection_id)
    hidden = _api_hidden(db, user, ws)
    _, sp = rc.contents(db, c, hidden)
    return _out(c, sp, highlight_ids=rc.item_ids(db, c, hidden))


@api_router.post("/workspaces/{workspace_id}/collections/{collection_id}/highlights")
def api_add(collection_id: uuid.UUID, body: AddIn, ws: Workspace = Depends(get_workspace), user: User = UserDep,
            db: Session = SessionDep):
    """Add highlights. Ids already in the collection are skipped; an id you can't see refuses the whole request."""
    c = _api_get(db, ws, collection_id)
    billing.require(db, ws, rc.FEATURE)
    try:
        added = rc.add(db, ws, c, body.highlight_ids, user.id, _api_hidden(db, user, ws))
    except rc.CollectionError as e:
        raise HTTPException(422, str(e))
    db.commit()
    return {"added": added}


@api_router.delete("/workspaces/{workspace_id}/collections/{collection_id}/highlights/{highlight_id}",
                   status_code=204)
def api_remove(collection_id: uuid.UUID, highlight_id: uuid.UUID, request: Request, ws: Workspace = Depends(get_workspace_owner_action),
               user: User = UserDep, db: Session = SessionDep):
    require_role(request, "editor")  # allowed while the workspace is read-only
    c = _api_get(db, ws, collection_id)
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id in _api_hidden(db, user, ws):
        raise HTTPException(404, "highlight not found")
    rc.remove(db, c, [highlight_id])
    db.commit()


@api_router.delete("/workspaces/{workspace_id}/collections/{collection_id}", status_code=204)
def api_delete(collection_id: uuid.UUID, request: Request, ws: Workspace = Depends(get_workspace_owner_action),
               user: User = UserDep, db: Session = SessionDep):
    require_role(request, "editor")  # allowed while the workspace is read-only
    c = _api_get(db, ws, collection_id)
    audit.record(db, "collection.deleted", request=request, actor=user, workspace_id=ws.id, target=c.name)
    db.delete(c)
    db.commit()

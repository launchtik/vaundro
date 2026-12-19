"""Search by meaning (app/meaning.py): the owner's setting on the workspace page, the API for it, and the API's
search by meaning.

The search pages themselves ask for it with `by=meaning` (app/search_web.py). Only an owner chooses where the
vectors are made, because with the workspace's own key every interview goes to that AI server.

API (under /api/v1):
- `GET` / `PUT /workspaces/{id}/meaning-search` `{"source": "built_in" | "own_key" | "off", "model": "..."}`
  the owner's setting, with how far the vectors are.
- `GET /workspaces/{id}/search?by=meaning` and `GET /projects/{id}/search?by=meaning` search by meaning
  (app/api/workspaces.py, app/api/projects.py call `api_search` here).
"""
from __future__ import annotations

import uuid
from typing import Literal, Sequence

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from markupsafe import escape
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, meaning
from app.api.deps import SessionDep, get_workspace, require_role
from app.models import Highlight, Transcript, User, Workspace
from app.schemas import SearchHit
from app.web import WebUser, _redirect, _ws

router = APIRouter(include_in_schema=False)
api_router = APIRouter(tags=["search"])

SOURCE_WORDS = {
    "built_in": "the built-in model on this server",
    "own_key": "this workspace's own AI server",
    "off": "off",
}


def _apply(request: Request, db: Session, ws: Workspace, source: str, model: str, actor: User | None) -> str | None:
    """Saves an owner's choice; returns a problem to show instead, or None."""
    if source not in meaning.SOURCES:
        return "Choose how search by meaning should work."
    model = " ".join((model or "").split())[:200]
    if source == "own_key" and not model:
        return "Type the name of the embeddings model on your AI server, such as text-embedding-3-small."
    if source == ws.meaning_search and (source != "own_key" or model == (ws.meaning_model or "")):
        return None
    meaning.set_source(db, ws, source, model or None)
    audit.record(db, "meaning_search.settings", request=request, actor=actor, workspace_id=ws.id, source=source,
                 model=model if source == "own_key" else None)
    db.commit()
    return None


@router.post("/w/{slug}/meaning-search")
def set_meaning_search(request: Request, slug: str, source: str = Form(""), model: str = Form(""),
                       user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    problem = _apply(request, db, ws, source, model, user)
    if problem:
        return _redirect(f"/w/{ws.slug}/ai-settings#meaning-search", problem)
    if ws.meaning_search == "off":
        msg = "Search by meaning is off for this workspace, and its stored vectors are deleted."
    else:
        msg = (f"Search by meaning now uses {SOURCE_WORDS[ws.meaning_search]}. Interviews are prepared in the "
               "background; search by words works meanwhile.")
    return _redirect(f"/w/{ws.slug}/ai-settings#meaning-search", msg)


# --- API ------------------------------------------------------------------------------------------------------------

class MeaningSettingsIn(BaseModel):
    source: Literal["built_in", "own_key", "off"]
    model: str | None = Field(None, max_length=200, description="The embeddings model on the workspace's own AI "
                                                                 "server; needed for own_key.")


class MeaningSettingsOut(BaseModel):
    source: str
    model: str | None
    state: str = Field(description="ready | preparing | failing | off | demo | server_off | no_pgvector | "
                                   "no_model | own_key_unset")
    message: str
    interviews_ready: int
    interviews: int


def _settings_out(db: Session, ws: Workspace) -> MeaningSettingsOut:
    st = meaning.status(db, ws)
    return MeaningSettingsOut(source=ws.meaning_search, model=ws.meaning_model, state=st.state, message=st.message,
                              interviews_ready=st.indexed, interviews=st.total)


@api_router.get("/workspaces/{workspace_id}/meaning-search", response_model=MeaningSettingsOut)
def api_settings(ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    return _settings_out(db, ws)


@api_router.put("/workspaces/{workspace_id}/meaning-search", response_model=MeaningSettingsOut)
def api_put_settings(body: MeaningSettingsIn, request: Request, ws: Workspace = Depends(get_workspace),
                     db: Session = SessionDep):
    """Owners only. own_key sends every interview to the workspace's own AI server to make vectors."""
    require_role(request, "owner")
    problem = _apply(request, db, ws, body.source, body.model or "", getattr(request.state, "user", None))
    if problem:
        raise HTTPException(422, problem)
    return _settings_out(db, ws)


def api_search(db: Session, ws: Workspace, q: str, *, project_id: uuid.UUID | None = None,
               hidden: Sequence[uuid.UUID] = (), tag_id: uuid.UUID | None = None, limit: int = 20) -> list[SearchHit]:
    """Search by meaning for the API: like word search's hits, one per interview (its closest passage) and one per
    highlight, closest first. ``rank`` is the similarity, from -1 to 1. 409 when it can't run here."""
    conds, params = [], {}
    if tag_id:
        conds += ["i.highlight_id IS NOT NULL",
                  "EXISTS (SELECT 1 FROM highlight_tags ht WHERE ht.highlight_id = h.id AND ht.tag_id = :f_tag)"]
        params["f_tag"] = tag_id
    try:
        found = meaning.find(db, ws, q, project_id=project_id, hidden=hidden, conditions=conds, params=params,
                             limit=max(limit * 3, meaning.MAX_RESULTS))
    except meaning.Unavailable as e:
        raise HTTPException(409, e.message)
    hl_ids = [h.highlight_id for h in found.hits if h.highlight_id]
    hls = {h.id: h for h in db.scalars(select(Highlight).where(Highlight.id.in_(hl_ids)))} if hl_ids else {}
    t_ids = [h.transcript_id for h in found.hits if h.transcript_id and not h.highlight_id]
    ts = {t.id: t for t in db.scalars(select(Transcript).where(Transcript.id.in_(t_ids)))} if t_ids else {}
    out: list[SearchHit] = []
    seen: set[uuid.UUID] = set()
    for hit in found.hits:
        if hit.highlight_id:
            h = hls.get(hit.highlight_id)
            if h is None or h.id in seen:
                continue
            seen.add(h.id)
            body = h.text + (f" / {h.note}" if h.note else "")
            out.append(SearchHit(kind="highlight", id=h.id, project_id=hit.project_id, transcript_id=h.transcript_id,
                                 title=h.text[:80], snippet=str(escape(body[:420])), rank=round(hit.score, 4)))
        else:
            t = ts.get(hit.transcript_id)
            if t is None or t.id in seen:
                continue
            seen.add(t.id)
            passage = t.body[hit.start_offset:hit.end_offset] if hit.start_offset is not None else ""
            out.append(SearchHit(kind="transcript", id=t.id, project_id=hit.project_id, transcript_id=t.id,
                                 title=t.title, snippet=str(escape(passage[:420])), rank=round(hit.score, 4)))
        if len(out) >= limit:
            break
    return out

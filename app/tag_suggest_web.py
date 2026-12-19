"""AI tag suggestions (app/ai/tag_suggest.py): the panel on an interview, the review page for a project, the
workspace switch for new interviews, and the API.

Editors and owners ask for suggestions and decide on them; viewers see neither. Only an owner turns on suggestions
for new interviews, because each one then spends the workspace's own AI key without anyone clicking a button.

API (under /api/v1):
- `GET /projects/{id}/tag-suggestions` pending suggestions (`?transcript_id=` for one interview).
- `POST /projects/{id}/transcripts/{tid}/ai/tag-suggestions` asks the AI now; returns the run and what it suggested.
- `POST /projects/{id}/tag-suggestions/{sid}/accept` puts the tag on the highlight (made if needed).
- `POST /projects/{id}/tag-suggestions/{sid}/reject` never suggests that tag for those words again.
- `GET` / `PUT /workspaces/{id}/tag-suggestions` `{"new_interviews": true}` the owner's switch.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.ai import tag_suggest as ts
from app.ai.providers import AIError
from app.api.deps import SessionDep, UserDep, get_project, get_workspace, require_role
from app.models import Project, TagSuggestion, TagSuggestionRun, Transcript, User, Workspace
from app.web import WebUser, _back, _project, _redirect, _render, _transcript, _ws

router = APIRouter(include_in_schema=False)
api_router = APIRouter(tags=["ai"])


def _here(p: Project, t: Transcript | uuid.UUID) -> str:
    tid = t if isinstance(t, uuid.UUID) else t.id
    return f"/p/{p.id}/t/{tid}#suggestions"


def _ran_note(run: TagSuggestionRun) -> str:
    if run.made == 0:
        return "No new tag suggestions for this interview."
    n = run.made
    return f"{n} tag suggestion{'s' if n != 1 else ''} to review. Nothing is tagged until you accept one."


def _get(db: Session, p: Project, suggestion_id: uuid.UUID) -> TagSuggestion:
    try:
        return ts.get(db, p, suggestion_id)
    except LookupError:
        raise HTTPException(404, "suggestion not found")


# --- pages ----------------------------------------------------------------------------------------------------------

@router.post("/p/{project_id}/t/{transcript_id}/ai/tag-suggestions")
def ask_for_suggestions(request: Request, project_id: uuid.UUID, transcript_id: uuid.UUID, user: User = WebUser,
                        db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    try:
        run = ts.suggest(db, t)
    except AIError as e:
        return _redirect(_here(p, t), e.message, help=e.help)
    return _redirect(_here(p, t), _ran_note(run))


@router.post("/p/{project_id}/tag-suggestions/{suggestion_id}/accept")
def accept_suggestion(request: Request, project_id: uuid.UUID, suggestion_id: uuid.UUID, user: User = WebUser,
                      db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    s = _get(db, p, suggestion_id)
    back = _back(request, _here(p, s.transcript_id))
    name = s.tag.name
    try:
        ts.accept(db, p, s, user.id)
    except ts.SuggestionError as e:
        db.rollback()
        return _redirect(back, str(e))
    db.commit()
    return _redirect(back, f"Tagged {name}.")


@router.post("/p/{project_id}/tag-suggestions/{suggestion_id}/reject")
def reject_suggestion(request: Request, project_id: uuid.UUID, suggestion_id: uuid.UUID, user: User = WebUser,
                      db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    s = _get(db, p, suggestion_id)
    back = _back(request, _here(p, s.transcript_id))
    try:
        ts.reject(db, s, user.id)
    except ts.SuggestionError as e:
        return _redirect(back, str(e))
    db.commit()
    return _redirect(back)


@router.post("/p/{project_id}/t/{transcript_id}/tag-suggestions/reject-all")
def reject_all(request: Request, project_id: uuid.UUID, transcript_id: uuid.UUID, user: User = WebUser,
               db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    items = ts.pending(db, p.id, t.id)
    for s in items:
        ts.reject(db, s, user.id)
    db.commit()
    n = len(items)
    return _redirect(_back(request, _here(p, t)),
                     f"Rejected {n} suggestion{'s' if n != 1 else ''}." if n else None)


@router.get("/p/{project_id}/suggestions", response_class=HTMLResponse)
def review_page(request: Request, project_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    items = ts.pending(db, p.id)
    by_interview: dict[uuid.UUID, list] = {}
    for g in ts.groups(items):
        by_interview.setdefault(g["transcript_id"], []).append(g)
    titles = dict(db.execute(select(Transcript.id, Transcript.title)
                             .where(Transcript.id.in_(list(by_interview)))).all()) if by_interview else {}
    interviews = sorted(({"id": tid, "title": titles.get(tid, "Interview"), "groups": gs}
                         for tid, gs in by_interview.items()), key=lambda x: x["title"].casefold())
    failed = db.scalars(select(TagSuggestionRun).where(TagSuggestionRun.project_id == p.id,
                                                       TagSuggestionRun.status == "failed")
                        .order_by(TagSuggestionRun.created_at.desc()).limit(3)).all()
    return _render(request, "suggestions.html", ws=ws, project=p, interviews=interviews, total=len(items),
                   failed=failed, titles_failed={r.transcript_id: r.transcript.title for r in failed},
                   auto=ws.ai_tag_suggestions)


@router.post("/w/{slug}/tag-suggestions")
def set_new_interviews(request: Request, slug: str, on: str = Form(""), user: User = WebUser,
                       db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    want = on == "1"
    if want != ws.ai_tag_suggestions:
        ts.set_new_interviews(db, ws, want)
        audit.record(db, "tag_suggestions.settings", request=request, actor=user, workspace_id=ws.id,
                     new_interviews=want)
        db.commit()
    msg = ("New interviews now get tag suggestions on this workspace's AI key." if want
           else "New interviews no longer get tag suggestions by themselves.")
    return _redirect(f"/w/{ws.slug}/ai-settings", msg)


# --- API ------------------------------------------------------------------------------------------------------------

class SuggestionOut(BaseModel):
    id: uuid.UUID
    transcript_id: uuid.UUID
    tag_id: uuid.UUID
    tag_name: str
    highlight_id: uuid.UUID | None
    start_offset: int
    end_offset: int
    start_ms: int | None
    quote: str
    reason: str | None
    status: str
    created_at: datetime


class RunOut(BaseModel):
    id: uuid.UUID
    transcript_id: uuid.UUID
    status: str
    trigger: str
    provider: str | None
    model: str | None
    made: int
    dropped: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class RunResult(BaseModel):
    run: RunOut
    suggestions: list[SuggestionOut]


class AcceptOut(BaseModel):
    suggestion: SuggestionOut
    highlight_id: uuid.UUID


class SettingsIn(BaseModel):
    new_interviews: bool


class SettingsOut(BaseModel):
    new_interviews: bool


def _out(s: TagSuggestion) -> SuggestionOut:
    return SuggestionOut(id=s.id, transcript_id=s.transcript_id, tag_id=s.tag_id, tag_name=s.tag.name,
                         highlight_id=s.highlight_id, start_offset=s.start_offset, end_offset=s.end_offset,
                         start_ms=s.start_ms, quote=s.quote, reason=s.reason, status=s.status,
                         created_at=s.created_at)


def _run_out(r: TagSuggestionRun) -> RunOut:
    return RunOut(id=r.id, transcript_id=r.transcript_id, status=r.status, trigger=r.trigger, provider=r.provider,
                  model=r.model, made=r.made, dropped=r.dropped, error=r.error, created_at=r.created_at,
                  finished_at=r.finished_at)


@api_router.get("/projects/{project_id}/tag-suggestions", response_model=list[SuggestionOut])
def api_pending(request: Request, transcript_id: uuid.UUID | None = None, project: Project = Depends(get_project),
                db: Session = SessionDep):
    """Pending suggestions, oldest interview passage first. Editors only: viewers don't decide on them."""
    require_role(request, "editor")
    return [_out(s) for s in ts.pending(db, project.id, transcript_id)]


@api_router.post("/projects/{project_id}/transcripts/{transcript_id}/ai/tag-suggestions", response_model=RunResult)
def api_suggest(transcript_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    """Ask the AI, on the workspace's own key, which of the workspace's tags fit passages of this interview.
    Nothing is tagged: each suggestion waits for a person to accept or reject it."""
    t = db.get(Transcript, transcript_id)
    if t is None or t.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    run = ts.suggest(db, t)
    made = db.scalars(select(TagSuggestion).where(TagSuggestion.run_id == run.id)).unique().all()
    return RunResult(run=_run_out(run), suggestions=[_out(s) for s in made])


@api_router.post("/projects/{project_id}/tag-suggestions/{suggestion_id}/accept", response_model=AcceptOut)
def api_accept(suggestion_id: uuid.UUID, user: User = UserDep, project: Project = Depends(get_project),
               db: Session = SessionDep):
    s = _get(db, project, suggestion_id)
    try:
        h = ts.accept(db, project, s, user.id)
    except ts.SuggestionError as e:
        db.rollback()
        raise HTTPException(409, str(e))
    db.commit()
    return AcceptOut(suggestion=_out(s), highlight_id=h.id)


@api_router.post("/projects/{project_id}/tag-suggestions/{suggestion_id}/reject", response_model=SuggestionOut)
def api_reject(suggestion_id: uuid.UUID, user: User = UserDep, project: Project = Depends(get_project),
               db: Session = SessionDep):
    s = _get(db, project, suggestion_id)
    try:
        ts.reject(db, s, user.id)
    except ts.SuggestionError as e:
        raise HTTPException(409, str(e))
    db.commit()
    return _out(s)


@api_router.get("/workspaces/{workspace_id}/tag-suggestions", response_model=SettingsOut)
def api_settings(ws: Workspace = Depends(get_workspace)):
    return SettingsOut(new_interviews=ws.ai_tag_suggestions)


@api_router.put("/workspaces/{workspace_id}/tag-suggestions", response_model=SettingsOut)
def api_put_settings(body: SettingsIn, request: Request, ws: Workspace = Depends(get_workspace),
                     db: Session = SessionDep):
    """Owners only. On: each new interview is sent to the workspace's AI provider for tag suggestions."""
    require_role(request, "owner")
    if body.new_interviews != ws.ai_tag_suggestions:
        ts.set_new_interviews(db, ws, body.new_interviews)
        audit.record(db, "tag_suggestions.settings", request=request, workspace_id=ws.id,
                     new_interviews=body.new_interviews)
        db.commit()
    return SettingsOut(new_interviews=ws.ai_tag_suggestions)

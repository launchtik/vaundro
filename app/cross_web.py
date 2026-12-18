"""Questions across projects (app/ai/cross.py): the page `/w/{slug}/ask` and its API.

Access: anyone who can read the workspace reads the saved answers whose every project they can see; editors ask new
questions, since each one is a call to the AI on the workspace's own key. On the hosted service asking is the
"cross_project_ai" plan feature (Team and Business); answers already saved stay readable after a plan change.

API (under /api/v1):
- `POST /workspaces/{id}/ai/ask` `{"question": "...", "project_ids": [...]}` (`project_ids` optional: every project
  the caller can see). Needs a write token and the editor role.
- `GET /workspaces/{id}/ai/answers?limit=20` saved answers the caller may read, newest first.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app import auth
from app.ai import cross, team
from app.ai import settings as ai_settings
from app.ai.providers import AIError
from app.api.deps import SessionDep, UserDep, get_workspace
from app.models import CrossAnswer, Transcript, User, Workspace
from app.web import WebUser, _redirect, _render, _uuid_or_none, _ws

router = APIRouter(include_in_schema=False)
api_router = APIRouter(tags=["ai"])


def _project_ids(values: list[str]) -> list[uuid.UUID]:
    out = []
    for v in values:
        try:
            out.append(uuid.UUID(str(v)))
        except ValueError:
            raise HTTPException(422, "that id is not valid")
    return list(dict.fromkeys(out))


@router.get("/w/{slug}/ask", response_class=HTMLResponse)
def ask_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    st = getattr(request.state, "plan_state", None)
    projects = cross.visible_projects(db, user, ws)
    answers = cross.answers_for(db, ws, user)
    selected = request.query_params.get("r")
    if selected and not any(str(a.id) == selected for a in answers):
        # An older answer, opened from the shared AI history or a link, is shown even when 20 newer ones exist.
        older = db.get(CrossAnswer, _uuid_or_none(selected)) if _uuid_or_none(selected) else None
        hidden = set(auth.hidden_project_ids(db, user, [ws.id]))
        if older and older.workspace_id == ws.id and not hidden.intersection(older.project_ids):
            answers.insert(0, older)
    if selected:  # the answer that was just asked comes first
        answers.sort(key=lambda a: str(a.id) != selected)
    names = {str(p.id): p.name for p in projects}  # today's names; an answer keeps the name it was asked with
    cited = {uuid.UUID(c["transcript_id"]) for a in answers for c in a.result.get("citations", [])
             if c.get("transcript_id")}
    recordings = {str(i): url for i, url in db.execute(select(Transcript.id, Transcript.recording_url)
                                                         .where(Transcript.id.in_(cited))) if url} if cited else {}
    return _render(request, "cross.html", ws=ws, projects=projects, answers=answers, names=names,
                   spreads={a.id: cross.answer_spread(a) for a in answers}, recordings=recordings,
                   allowed=cross.allowed(db, ws, st), private_ids={str(p.id) for p in projects if p.private},
                   ai=ai_settings.read(db, ws.id), back=f"/w/{ws.slug}/ask",
                   template_questions=team.questions(db, ws, st), prefill=request.query_params.get("q", "")[:2000])


@router.post("/w/{slug}/ask")
async def ask_post(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    form = await request.form()
    question = str(form.get("question", ""))
    ids = _project_ids([str(v) for v in form.getlist("project")])
    try:
        # in a worker thread: an async route that waits on the AI here would stop every other request meanwhile
        a = await run_in_threadpool(cross.ask, db, ws, user, question, ids or None,
                                    st=getattr(request.state, "plan_state", None))
    except AIError as e:
        return _redirect(f"/w/{ws.slug}/ask", e.message, help=e.help)
    return _redirect(f"/w/{ws.slug}/ask?r={a.id}#answer-{a.id}")


# --- API -----------------------------------------------------------------------------------------

class CrossAskIn(BaseModel):
    question: str = Field(min_length=1, max_length=cross.MAX_QUESTION)
    project_ids: list[uuid.UUID] | None = Field(None, description="Leave out to ask every project you can see")


class CrossAnswerOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    question: str
    project_ids: list[uuid.UUID]
    result: dict
    provider: str
    model: str
    created_at: datetime

    model_config = {"from_attributes": True}


@api_router.post("/workspaces/{workspace_id}/ai/ask", response_model=CrossAnswerOut)
def api_ask(body: CrossAskIn, ws: Workspace = Depends(get_workspace), user: User = UserDep,
            db: Session = SessionDep):
    """Answer a question from several projects' interviews and highlights, citing exact quotes.

    Each citation names its project and has `verified`: whether the quote was found word for word. `limitations`
    and `projects` (what was read from each project, and what was quoted) say what the answer can't tell.
    """
    return cross.ask(db, ws, user, body.question, list(dict.fromkeys(body.project_ids or [])) or None)


@api_router.get("/workspaces/{workspace_id}/ai/answers", response_model=list[CrossAnswerOut])
def api_answers(limit: int = Query(20, ge=1, le=100), ws: Workspace = Depends(get_workspace), user: User = UserDep,
                db: Session = SessionDep):
    """Saved answers across projects that you may read (you can see every project each one used), newest first."""
    return cross.answers_for(db, ws, user, limit)

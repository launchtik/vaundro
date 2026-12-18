"""Evidence checks (app/ai/evidence.py): the pages under `/w/{slug}/evidence` and their API.

Access: anyone who can read the workspace reads the saved checks whose every project they can see; editors run new
ones, since each is a call to the AI on the workspace's own key. On the hosted service running a check is the
"evidence_ai" plan feature (Team and Business); checks already saved stay readable after a plan change.

API (under /api/v1):
- `POST /workspaces/{id}/ai/evidence` `{"claim": "...", "project_ids": [...], "decision_id": "..."}`: `claim` or
  `decision_id` (or both: the claim then replaces the note's title); `project_ids` optional (every project the caller
  can see, or the decision's project). Needs a write token and the editor role.
- `GET /workspaces/{id}/ai/evidence?limit=20&decision_id=` saved checks the caller may read, newest first.
- `GET /workspaces/{id}/ai/evidence/{check_id}` one of them.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.ai import evidence
from app.ai import settings as ai_settings
from app.ai.cross import visible_projects
from app.ai.providers import AIError
from app.api.deps import SessionDep, UserDep, get_workspace
from app.models import Decision, DecisionEvidence, Transcript, User, Workspace
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)
api_router = APIRouter(tags=["ai"])


def _ids(values: list[str]) -> list[uuid.UUID]:
    out = []
    for v in values:
        try:
            out.append(uuid.UUID(str(v)))
        except ValueError:
            raise HTTPException(422, "that id is not valid")
    return list(dict.fromkeys(out))


def _one_id(raw) -> uuid.UUID | None:
    raw = str(raw or "").strip()
    return _ids([raw])[0] if raw else None


@router.get("/w/{slug}/evidence", response_class=HTMLResponse)
def evidence_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    projects = visible_projects(db, user, ws)
    chosen = request.query_params.get("project")
    return _render(request, "evidence.html", ws=ws, projects=projects, checks=evidence.checks_for(db, ws, user),
                   names={str(p.id): p.name for p in projects}, chosen=chosen,
                   allowed=evidence.allowed(db, ws, getattr(request.state, "plan_state", None)),
                   ai=ai_settings.read(db, ws.id))


@router.post("/w/{slug}/evidence")
async def evidence_post(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    form = await request.form()
    decision_id = _one_id(form.get("decision"))
    back = str(form.get("back", ""))
    try:
        # in a worker thread: an async route that waits on the AI here would stop every other request meanwhile
        c = await run_in_threadpool(evidence.check, db, ws, user, str(form.get("claim", "")),
                                    _ids([str(v) for v in form.getlist("project")]) or None, decision_id,
                                    st=getattr(request.state, "plan_state", None))
    except AIError as e:
        d = db.get(Decision, decision_id) if decision_id else None
        here = f"/p/{d.project_id}/d/{d.id}#weigh" if d and back == "decision" else f"/w/{ws.slug}/evidence"
        return _redirect(here, e.message, help=e.help)
    return _redirect(f"/w/{ws.slug}/evidence/{c.id}")


@router.get("/w/{slug}/evidence/{check_id}", response_class=HTMLResponse)
def check_page(slug: str, check_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    c = evidence.get_for(db, ws, user, check_id)
    if c is None:
        raise HTTPException(404, "evidence check not found")
    projects = visible_projects(db, user, ws)
    r = c.result
    quotes = r.get("evidence", []) + [s for f in r.get("contradictions", []) for s in (f["first"], f["second"])]
    cited = {uuid.UUID(q["transcript_id"]) for q in quotes if q.get("transcript_id")}
    recordings = {str(i): url for i, url in db.execute(select(Transcript.id, Transcript.recording_url)
                                                         .where(Transcript.id.in_(cited))) if url} if cited else {}
    decision = db.get(Decision, c.decision_id) if c.decision_id else None
    listed: dict[str, str] = {}
    if decision is not None:
        listed = {str(h): s for h, s in db.execute(
            select(DecisionEvidence.highlight_id, DecisionEvidence.stance).where(
                DecisionEvidence.decision_id == decision.id, DecisionEvidence.highlight_id.is_not(None)))}
    return _render(request, "evidence_check.html", ws=ws, c=c, r=r, names={str(p.id): p.name for p in projects},
                   recordings=recordings, decision=decision, listed=listed,
                   back=f"/w/{ws.slug}/evidence/{c.id}")


# --- API -----------------------------------------------------------------------------------------

class EvidenceIn(BaseModel):
    claim: str = Field("", max_length=evidence.MAX_CLAIM)
    project_ids: list[uuid.UUID] | None = Field(None, description="Leave out to use every project you can see "
                                                                   "(or the decision note's project)")
    decision_id: uuid.UUID | None = Field(None, description="Weigh this decision note (its title and question)")

    @model_validator(mode="after")
    def _something(self):
        if not self.claim.strip() and not self.decision_id:
            raise ValueError("give a claim or a decision_id")
        return self


class EvidenceOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    decision_id: uuid.UUID | None
    claim: str
    project_ids: list[uuid.UUID]
    result: dict
    provider: str
    model: str
    created_at: datetime

    model_config = {"from_attributes": True}


@api_router.post("/workspaces/{workspace_id}/ai/evidence", response_model=EvidenceOut)
def api_check(body: EvidenceIn, ws: Workspace = Depends(get_workspace), user: User = UserDep,
              db: Session = SessionDep):
    """Weigh a claim or a decision note against the interviews and highlights, citing exact quotes.

    `evidence` lists quotes for and against, each `explicit` (said outright) or `inferred`, with `verified` (found
    word for word). `contradictions` are pairs of verified quotes that can't both be true as said. `interviews`
    counts interviews (and participants) by where they stand, including those read in full that never discuss it
    and those not read in full. Counts of interviews are not statistical proof.
    """
    return evidence.check(db, ws, user, body.claim, list(dict.fromkeys(body.project_ids or [])) or None,
                          body.decision_id)


@api_router.get("/workspaces/{workspace_id}/ai/evidence", response_model=list[EvidenceOut])
def api_checks(limit: int = Query(20, ge=1, le=100), decision_id: uuid.UUID | None = None,
               ws: Workspace = Depends(get_workspace), user: User = UserDep, db: Session = SessionDep):
    """Saved evidence checks you may read (you can see every project each one used), newest first."""
    return evidence.checks_for(db, ws, user, limit, decision_id)


@api_router.get("/workspaces/{workspace_id}/ai/evidence/{check_id}", response_model=EvidenceOut)
def api_check_one(check_id: uuid.UUID, ws: Workspace = Depends(get_workspace), user: User = UserDep,
                  db: Session = SessionDep):
    c = evidence.get_for(db, ws, user, check_id)
    if c is None:
        raise HTTPException(404, "evidence check not found")
    return c

"""Pages for the team's side of the AI (app/ai/team.py, master plan step 62).

- /w/{slug}/ai-history: every question asked in the workspace that the reader may open, by whom and when
  (plan feature "ai_history").
- /w/{slug}/team-ai: the workspace's AI instructions (owners) and research question templates (editors). Removing
  either is always allowed, also when the plan no longer includes them.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, auth, billing
from app.ai import team
from app.api.deps import SessionDep
from app.models import User, Workspace
from app.web import WebUser, _hidden, _redirect, _render, _uuid, _uuid_or_none, _ws

router = APIRouter(include_in_schema=False)


def _st(request: Request):
    return getattr(request.state, "plan_state", None)


@router.get("/w/{slug}/ai-history", response_class=HTMLResponse)
def history_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    st = _st(request)
    allowed = billing.allows(db, ws, team.HISTORY, st)
    text = request.query_params.get("q", "")
    person = _uuid_or_none(request.query_params.get("by", ""))
    try:
        page = max(1, min(int(request.query_params.get("page", "1")), 1000))
    except ValueError:
        page = 1
    entries, more = team.history(db, ws, _hidden(request, db, ws), text, person, page) if allowed else ([], False)
    people = team.askers(db, ws) if allowed else []
    names = {u.id: u.display_name for u in people}
    return _render(request, "ai_history.html", ws=ws, entries=entries, more=more, page=page, text=text,
                   person=person, people=people, names=names, allowed=allowed,
                   problem=billing.feature_problem(db, ws, team.HISTORY, st))


def _settings_page(request: Request, db: Session, ws: Workspace, **ctx) -> HTMLResponse:
    st = _st(request)
    return _render(request, "team_ai.html", ws=ws, note=team.instructions(db, ws.id),
                   templates=team.custom_templates(db, ws), built_in=team.BUILT_IN,
                   instructions_on=billing.allows(db, ws, team.INSTRUCTIONS, st),
                   templates_on=billing.allows(db, ws, team.TEMPLATES, st),
                   instructions_problem=billing.feature_problem(db, ws, team.INSTRUCTIONS, st),
                   templates_problem=billing.feature_problem(db, ws, team.TEMPLATES, st),
                   max_instructions=team.MAX_INSTRUCTIONS, max_templates=team.MAX_TEMPLATES, **ctx)


@router.get("/w/{slug}/team-ai", response_class=HTMLResponse)
def settings_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _settings_page(request, db, _ws(request, db, slug, "viewer"))


@router.post("/w/{slug}/team-ai/instructions", response_class=HTMLResponse)
async def save_instructions(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")  # clearing works while the workspace is read-only
    if not auth.has_role(request.state.role, "owner"):
        raise HTTPException(403, "only a workspace owner can change the AI instructions")
    body = str((await request.form()).get("body", ""))
    if body.strip():
        billing.require(db, ws, team.INSTRUCTIONS, _st(request))
        billing.check_writable(db, ws, _st(request))
    try:
        changed = team.set_instructions(db, ws, body, user.id)
    except team.TeamAIError as e:
        return _settings_page(request, db, ws, error=str(e), draft=body)
    if not changed:
        return _redirect(f"/w/{ws.slug}/team-ai", "Saved. Nothing changed.")
    audit.record(db, "ai.instructions_changed" if body.strip() else "ai.instructions_removed", request=request,
                 actor=user, workspace_id=ws.id)
    db.commit()
    return _redirect(f"/w/{ws.slug}/team-ai", "Instructions saved. The next AI run in this workspace uses them."
                     if body.strip() else "Instructions removed.")


@router.post("/w/{slug}/team-ai/templates", response_class=HTMLResponse)
async def add_template(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    billing.require(db, ws, team.TEMPLATES, _st(request))
    text = str((await request.form()).get("question", ""))
    try:
        team.add_template(db, ws, text, user.id)
    except team.TeamAIError as e:
        return _settings_page(request, db, ws, template_error=str(e), template_draft=text)
    db.commit()
    return _redirect(f"/w/{ws.slug}/team-ai#templates", "Template added. It shows next to every question box here.")


@router.post("/w/{slug}/team-ai/templates/{template_id}/delete")
def delete_template(slug: str, template_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, f"this needs the editor role in the workspace (you are {request.state.role})")
    if team.delete_template(db, ws, _uuid(template_id)) is None:
        raise HTTPException(404, "template not found")
    db.commit()
    return _redirect(f"/w/{ws.slug}/team-ai#templates", "Template deleted.")

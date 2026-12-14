"""AI endpoints: settings per workspace (bring your own key), themes, summaries, Q&A."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.ai import analysis
from app.ai import settings as ai_settings
from app.api.deps import SessionDep, get_project, get_workspace, get_workspace_owner_action, require_role
from app.models import AIResult, Project, Transcript, Workspace
from app.schemas import AIResultOut, AISettingsIn, AISettingsOut, AskIn, ThemeTagOut

router = APIRouter(tags=["ai"])


@router.get("/workspaces/{workspace_id}/ai-settings", response_model=AISettingsOut)
def get_ai_settings(ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """Which provider and model this workspace uses, and whether a key is set. The key is never returned."""
    return ai_settings.read(db, ws.id)


@router.put("/workspaces/{workspace_id}/ai-settings", response_model=AISettingsOut)
def put_ai_settings(body: AISettingsIn, request: Request, ws: Workspace = Depends(get_workspace_owner_action), db: Session = SessionDep):
    """Save the provider, model, server URL and API key. Owners only.

    Leave `api_key` out to keep the saved one, unless the provider or `base_url` changes: then the
    saved key is removed (`notice` says so) so it never goes to a new server.
    """
    require_role(request, "owner")
    saved = ai_settings.save(db, ws.id, body.provider, body.model, body.api_key, body.base_url, body.api_version)
    audit.record(db, "ai_key.saved" if (body.api_key or "").strip() else "ai_settings.saved", request=request,
                 workspace_id=ws.id, **ai_settings.audit_details(saved))
    db.commit()
    return saved


@router.delete("/workspaces/{workspace_id}/ai-settings", status_code=204)
def delete_ai_settings(request: Request, ws: Workspace = Depends(get_workspace_owner_action), db: Session = SessionDep):
    """Forget this workspace's key and settings (server defaults apply again). Owners only."""
    require_role(request, "owner")
    ai_settings.clear(db, ws.id)
    audit.record(db, "ai_key.removed", request=request, workspace_id=ws.id)
    db.commit()
    return Response(status_code=204)


@router.post("/projects/{project_id}/ai/themes", response_model=AIResultOut)
def find_themes(project: Project = Depends(get_project), db: Session = SessionDep):
    """Group the project's highlights into themes. Calls the AI provider on the workspace's key."""
    return analysis.themes(db, project)


@router.post("/projects/{project_id}/transcripts/{transcript_id}/ai/summary", response_model=AIResultOut)
def summarize_transcript(transcript_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    """Summarise one interview, with key points backed by exact quotes."""
    t = db.get(Transcript, transcript_id)
    if t is None or t.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    return analysis.summarize(db, t)


@router.post("/projects/{project_id}/ai/ask", response_model=AIResultOut)
def ask(body: AskIn, project: Project = Depends(get_project), db: Session = SessionDep):
    """Answer a question from the project's interviews, citing exact quotes.

    Each citation has `verified`: whether the quote was found word for word in the transcript.
    """
    return analysis.ask(db, project, body.question)


@router.get("/projects/{project_id}/ai/results", response_model=list[AIResultOut])
def list_results(kind: str | None = Query(None, pattern="^(themes|summary|answer)$"),
                 transcript_id: uuid.UUID | None = None, limit: int = Query(20, ge=1, le=100),
                 project: Project = Depends(get_project), db: Session = SessionDep):
    """Saved AI results, newest first, so they can be read again without another paid call."""
    q = select(AIResult).where(AIResult.project_id == project.id)
    if kind:
        q = q.where(AIResult.kind == kind)
    if transcript_id:
        q = q.where(AIResult.transcript_id == transcript_id)
    return db.scalars(q.order_by(AIResult.created_at.desc()).limit(limit)).all()


@router.post("/projects/{project_id}/ai/results/{result_id}/themes/{index}/tag", response_model=ThemeTagOut)
def theme_to_tag(result_id: uuid.UUID, index: int, project: Project = Depends(get_project), db: Session = SessionDep):
    """Make a project tag from one theme (by its position in the result) and add it to the theme's highlights."""
    result = db.get(AIResult, result_id)
    if result is None or result.project_id != project.id:
        raise HTTPException(404, "result not found")
    tag, n = ai_settings.save_theme_as_tag(db, project, result, index)
    return ThemeTagOut(tag_id=tag.id, tag_name=tag.name, tagged=n)

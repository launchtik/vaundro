import uuid
from typing import Literal

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import (access_log, audit, auth, billing, deletion, export, recycle_bin, scheduled_exports, services, spread,
                 workspace_import)
from app.api.deps import SessionDep, UserDep, get_workspace, get_workspace_owner_action, require_role
from app.models import Project, Tag, User, Workspace
from app.schemas import AuditEventOut, BinItemOut, BinRestoredOut, TranscriptViewOut, ProjectIn, ProjectOut, SearchHit, TagIn, TagUpdate, TagWithCount, WorkspaceIn, WorkspaceOut

router = APIRouter(prefix="/workspaces", tags=["workspaces"])
# Log ids are Postgres bigints; a larger number is refused instead of failing in the database.
BeforeQuery = Query(None, ge=-(2**63), le=2**63 - 1, description="the smallest `id` you have, for the next page")


@router.post("", response_model=WorkspaceOut, status_code=201)
def create_workspace(body: WorkspaceIn, user: User = UserDep, db: Session = SessionDep):
    """Create a workspace. You become its owner."""
    ws = Workspace(name=body.name, slug=body.slug)
    billing.claim_trial(ws, user)
    db.add(ws)
    try:
        db.flush()
        auth.add_member(db, ws.id, user.id, "owner")
        audit.record(db, "workspace.created", actor=user, workspace_id=ws.id, target=ws.name, via="API")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "slug already in use")
    db.refresh(ws)
    return ws


@router.get("", response_model=list[WorkspaceOut])
def list_workspaces(user: User = UserDep, db: Session = SessionDep):
    """The workspaces you are a member of."""
    return [ws for ws, _ in auth.workspaces_for(db, user)]


@router.get("/{workspace_id}", response_model=WorkspaceOut)
def get_workspace_(ws: Workspace = Depends(get_workspace)):
    return ws


@router.delete("/{workspace_id}", status_code=204)
def delete_workspace(request: Request, confirm: str = Query(..., description="the workspace's slug, to confirm"),
                     ws: Workspace = Depends(get_workspace_owner_action), db: Session = SessionDep):
    """Delete the workspace and everything in it (projects, transcripts, highlights, tags, AI results and key,
    members, invites). Owners only, with a write token; pass the workspace's slug as `confirm`. Cannot be undone."""
    require_role(request, "owner")
    if confirm != ws.slug:
        raise HTTPException(422, "confirm must be the workspace's slug")
    if problem := deletion.plan_problem(db, ws):
        raise HTTPException(409, problem)
    deletion.delete_workspace(db, ws, request=request)
    db.commit()
    return Response(status_code=204)


@router.get("/{workspace_id}/export")
def export_workspace(request: Request, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """Everything in the workspace as a zip file (see app/export.py for the layout). Owners only."""
    require_role(request, "owner")
    return export.export_response(db, request, ws, request.state.user)


@router.get("/{workspace_id}/export-schedule")
def get_export_schedule(request: Request, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """The workspace's scheduled exports (app/scheduled_exports.py) and the kept files. Owners only."""
    require_role(request, "owner")
    s = scheduled_exports.schedule(db, ws)
    return {"every": s.every if s else None, "next_run_at": s.next_run_at if s else None,
            "last_run_at": s.last_run_at if s else None,
            "exports": [{"id": f.id, "created_at": f.created_at, "size_bytes": f.size_bytes, "sha256": f.sha256,
                         "transcripts": f.transcripts} for f in scheduled_exports.files(db, ws)]}


@router.put("/{workspace_id}/export-schedule")
def put_export_schedule(request: Request, body: dict = Body(...), ws: Workspace = Depends(get_workspace),
                        db: Session = SessionDep):
    """Set how often an export is made: {"every": "week" | "month" | null}. null turns it off and deletes the kept
    exports. Team and Business plans on the hosted service. Owners only."""
    require_role(request, "owner")
    every = body.get("every")
    if every is not None and every not in scheduled_exports.EVERY:
        raise HTTPException(422, "every must be week, month or null")
    if every is not None:
        billing.require(db, ws, scheduled_exports.FEATURE)
    scheduled_exports.set_schedule(db, ws, every, request.state.user, request)
    db.commit()
    return get_export_schedule(request, ws, db)


@router.get("/{workspace_id}/scheduled-exports/{export_id}")
def download_scheduled_export(export_id: uuid.UUID, request: Request, ws: Workspace = Depends(get_workspace),
                              db: Session = SessionDep):
    """One kept export as a zip file. Owners only."""
    require_role(request, "owner")
    f = scheduled_exports.get_file(db, ws, export_id)
    if f is None:
        raise HTTPException(404, "export not found")
    return scheduled_exports.download(db, request, ws, request.state.user, f)


@router.post("/{workspace_id}/import")
def import_workspace(request: Request, file: UploadFile = File(..., description="a workspace export zip"),
                           dry_run: bool = Query(False, description="only check the file and say what would come in"),
                           add_members: bool = Query(False, description="add the export's members who have an "
                                                     "account with a confirmed email on this server"),
                           ws: Workspace = Depends(get_workspace_owner_action), db: Session = SessionDep):
    """Load a workspace export (from this or another Vaundro server) into this workspace, which must be empty.
    Owners only, with a write token. The whole file is checked first; on any problem nothing is written (422).
    See docs/export-import.md."""
    require_role(request, "owner")
    try:
        data = workspace_import.read_upload(file)
        res = workspace_import.run(db, ws, data, request.state.user, add_members=add_members, dry_run=dry_run,
                                   request=request)
    except workspace_import.ImportProblem as e:
        db.rollback()
        raise HTTPException(422, e.message)
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return {"imported": res.written, "summary": workspace_import.summary_line(res),
            "format_version": res.format_version, "source": res.source_name, "counts": res.counts,
            "members_added": res.members_added, "members_paused": res.members_paused,
            "members_not_on_this_server": res.members_not_here, "members_not_added": res.members_skipped,
            "members_outside_email_domains": res.members_outside,
            "ids_replaced": res.ids_replaced, "notes": res.notes}


@router.get("/{workspace_id}/access-log", response_model=list[TranscriptViewOut])
def transcript_access_log(request: Request, transcript_id: uuid.UUID | None = None, before: int | None = BeforeQuery,
                          limit: int = Query(100, ge=1, le=500), ws: Workspace = Depends(get_workspace),
                          db: Session = SessionDep):
    """Who opened which transcript (web, API, MCP, export), newest first. Owners only.
    Page with `before` (the smallest `id` you have)."""
    require_role(request, "owner")
    return access_log.for_workspace(db, ws.id, limit=limit, before=before, transcript_id=transcript_id)


@router.post("/{workspace_id}/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    project = Project(workspace_id=ws.id, name=body.name, description=body.description)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@router.get("/{workspace_id}/projects", response_model=list[ProjectOut])
def list_projects(request: Request, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """The workspace's projects, less private ones this account may not see."""
    hidden = auth.hidden_project_ids(db, request.state.user, [ws.id])
    return db.scalars(select(Project).where(Project.workspace_id == ws.id, Project.id.notin_(hidden))
                      .order_by(Project.created_at)).all()


@router.post("/{workspace_id}/tags", response_model=TagWithCount, status_code=201)
def create_tag(body: TagIn, request: Request, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    if body.project_id is not None:
        project = db.get(Project, body.project_id)
        if (project is None or project.workspace_id != ws.id
                or project.id in auth.hidden_project_ids(db, request.state.user, [ws.id])):
            raise HTTPException(422, "project_id is not in this workspace")
        auth.need_tag_role(auth.tag_role(db, request.state.user, body.project_id, request.state.role), "editor")
    tag = Tag(workspace_id=ws.id, project_id=body.project_id, name=body.name.strip(), color=body.color, description=body.description)
    db.add(tag)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a tag with this name already exists in this scope")
    db.refresh(tag)
    return tag


@router.get("/{workspace_id}/tags", response_model=list[TagWithCount])
def list_tags(request: Request, project_id: uuid.UUID | None = None, ws: Workspace = Depends(get_workspace),
              db: Session = SessionDep):
    """All tags in the workspace, or (with project_id) the tags usable in that project, with highlight counts."""
    hidden = auth.hidden_project_ids(db, request.state.user, [ws.id])
    if project_id is not None and (project_id in hidden or (p := db.get(Project, project_id)) is None
                                   or p.workspace_id != ws.id):
        raise HTTPException(404, "project not found")  # the same for a private project as for no project
    q = select(Tag).where(Tag.workspace_id == ws.id)
    if hidden:
        q = q.where(Tag.project_id.is_(None) | Tag.project_id.notin_(hidden))
    if project_id is not None:
        q = q.where((Tag.project_id.is_(None)) | (Tag.project_id == project_id))
    counts = spread.by_tag(db, ws.id, project_id, hidden=hidden)
    empty = spread.Spread()
    return [TagWithCount.model_validate(t).model_copy(update={
                "highlight_count": (s := counts.get(t.id, empty)).highlights,
                "interview_count": s.interviews, "participant_count": s.participants})
            for t in services.sort_tags(db.scalars(q).all())]


def _tag(request: Request, db: Session, ws: Workspace, tag_id: uuid.UUID) -> Tag:
    tag = db.get(Tag, tag_id)
    if (tag is None or tag.workspace_id != ws.id
            or (tag.project_id and tag.project_id in auth.hidden_project_ids(db, request.state.user, [ws.id]))):
        raise HTTPException(404, "tag not found")
    auth.need_tag_role(auth.tag_role(db, request.state.user, tag.project_id, request.state.role), "editor")
    return tag


@router.patch("/{workspace_id}/tags/{tag_id}", response_model=TagWithCount)
def update_tag(tag_id: uuid.UUID, body: TagUpdate, request: Request, ws: Workspace = Depends(get_workspace),
               db: Session = SessionDep):
    tag = _tag(request, db, ws, tag_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(tag, k, v.strip() if k == "name" and v else v)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a tag with this name already exists in this scope")
    db.refresh(tag)
    return tag


@router.delete("/{workspace_id}/tags/{tag_id}", status_code=204)
def delete_tag(tag_id: uuid.UUID, request: Request, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    tag = _tag(request, db, ws, tag_id)
    audit.record(db, "tag.deleted", request=request, workspace_id=ws.id, target=tag.name)
    recycle_bin.put(db, "tag", tag, actor=getattr(request.state, "user", None))
    db.commit()
    return Response(status_code=204)


@router.get("/{workspace_id}/search", response_model=list[SearchHit])
def search_workspace(request: Request, q: str = Query(min_length=1, max_length=200), tag_id: uuid.UUID | None = None,
                     limit: int = Query(20, ge=1, le=100), by: Literal["words", "meaning"] = "words",
                     ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """Full-text search across every project in the workspace this account can see. With `by=meaning`, the
    passages and highlights closest in meaning, whatever words they use (409 when that can't run here)."""
    hidden = auth.hidden_project_ids(db, request.state.user, [ws.id])
    if by == "meaning":
        from app.meaning_web import api_search
        return api_search(db, ws, q, hidden=hidden, tag_id=tag_id, limit=limit)
    return services.search(db, q, workspace_id=ws.id, tag_id=tag_id, limit=limit, hidden=hidden)


@router.get("/{workspace_id}/audit", response_model=list[AuditEventOut])
def audit_log(request: Request, before: int | None = BeforeQuery, limit: int = Query(100, ge=1, le=500),
              ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """The workspace's audit log, newest first: its members' sign-ins and changes to members, invites,
    the AI key, and deletions. Owners only. Page with `before` (the smallest `id` you have)."""
    require_role(request, "owner")
    return audit.for_workspace(db, ws.id, limit=limit, before=before)


# --- recycle bin (app/recycle_bin.py) -------------------------------------------------------------------------
# Editors and owners; items from a private project only for the people who can see it. Restoring and deleting for
# good both work while the workspace is read-only because of its plan: the bin keeps deleting what's past its window
# whatever the plan, and isn't in the export, so getting something back can't wait for a new plan.

def _bin_item(request: Request, db: Session, ws: Workspace, entry_id: uuid.UUID):
    try:
        return recycle_bin.get(db, ws.id, entry_id, request.state.user, request.state.role)
    except LookupError:
        raise HTTPException(404, "not in the recycle bin")


@router.get("/{workspace_id}/bin", response_model=list[BinItemOut])
def list_bin(request: Request, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    require_role(request, "editor")
    items = [e.item for e in recycle_bin.entries(db, ws.id, request.state.user, request.state.role)]
    db.commit()
    return items


@router.post("/{workspace_id}/bin/{entry_id}/restore", response_model=BinRestoredOut)
def restore_from_bin(entry_id: uuid.UUID, request: Request, ws: Workspace = Depends(get_workspace_owner_action),
                     db: Session = SessionDep):
    """Put a deleted item back where it was. Works while the workspace is read-only because of its plan."""
    require_role(request, "editor")
    b = _bin_item(request, db, ws, entry_id)
    out = BinRestoredOut(kind=b.kind, item_id=b.item_id)
    try:
        recycle_bin.restore(db, b, request=request)
    except recycle_bin.BinError as e:
        db.rollback()
        raise HTTPException(409, str(e))
    db.commit()
    return out


@router.delete("/{workspace_id}/bin/{entry_id}", status_code=204)
def delete_from_bin(entry_id: uuid.UUID, request: Request, ws: Workspace = Depends(get_workspace_owner_action),
                    db: Session = SessionDep):
    require_role(request, "editor")
    recycle_bin.delete_forever(db, _bin_item(request, db, ws, entry_id), request=request)
    db.commit()
    return Response(status_code=204)

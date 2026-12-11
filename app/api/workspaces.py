import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, auth, services
from app.api.deps import SessionDep, UserDep, get_workspace, require_role
from app.models import Project, Tag, User, Workspace
from app.schemas import AuditEventOut, ProjectIn, ProjectOut, SearchHit, TagIn, TagUpdate, TagWithCount, WorkspaceIn, WorkspaceOut

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.post("", response_model=WorkspaceOut, status_code=201)
def create_workspace(body: WorkspaceIn, user: User = UserDep, db: Session = SessionDep):
    """Create a workspace. You become its owner."""
    ws = Workspace(name=body.name, slug=body.slug)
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


@router.post("/{workspace_id}/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    project = Project(workspace_id=ws.id, name=body.name, description=body.description)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@router.get("/{workspace_id}/projects", response_model=list[ProjectOut])
def list_projects(ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    return db.scalars(select(Project).where(Project.workspace_id == ws.id).order_by(Project.created_at)).all()


@router.post("/{workspace_id}/tags", response_model=TagWithCount, status_code=201)
def create_tag(body: TagIn, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    if body.project_id is not None:
        project = db.get(Project, body.project_id)
        if project is None or project.workspace_id != ws.id:
            raise HTTPException(422, "project_id is not in this workspace")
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
def list_tags(project_id: uuid.UUID | None = None, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """All tags in the workspace, or (with project_id) the tags usable in that project, with highlight counts."""
    q = select(Tag).where(Tag.workspace_id == ws.id)
    if project_id is not None:
        q = q.where((Tag.project_id.is_(None)) | (Tag.project_id == project_id))
    counts = services.tag_counts(db, ws.id, project_id)
    return [TagWithCount.model_validate(t).model_copy(update={"highlight_count": counts.get(t.id, 0)})
            for t in db.scalars(q.order_by(Tag.name)).all()]


def _tag(db: Session, ws: Workspace, tag_id: uuid.UUID) -> Tag:
    tag = db.get(Tag, tag_id)
    if tag is None or tag.workspace_id != ws.id:
        raise HTTPException(404, "tag not found")
    return tag


@router.patch("/{workspace_id}/tags/{tag_id}", response_model=TagWithCount)
def update_tag(tag_id: uuid.UUID, body: TagUpdate, ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    tag = _tag(db, ws, tag_id)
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
    tag = _tag(db, ws, tag_id)
    audit.record(db, "tag.deleted", request=request, workspace_id=ws.id, target=tag.name)
    db.delete(tag)
    db.commit()
    return Response(status_code=204)


@router.get("/{workspace_id}/search", response_model=list[SearchHit])
def search_workspace(q: str = Query(min_length=1, max_length=200), tag_id: uuid.UUID | None = None,
                     limit: int = Query(20, ge=1, le=100), ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """Full-text search across every project in the workspace."""
    return services.search(db, q, workspace_id=ws.id, tag_id=tag_id, limit=limit)


@router.get("/{workspace_id}/audit", response_model=list[AuditEventOut])
def audit_log(request: Request, before: int | None = None, limit: int = Query(100, ge=1, le=500),
              ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    """The workspace's audit log, newest first: its members' sign-ins and changes to members, invites,
    the AI key, and deletions. Owners only. Page with `before` (the smallest `id` you have)."""
    require_role(request, "owner")
    return audit.for_workspace(db, ws.id, limit=limit, before=before)

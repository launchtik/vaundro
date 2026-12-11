from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import SessionDep, get_workspace
from app.models import Project, Tag, Workspace
from app.schemas import ProjectIn, ProjectOut, TagIn, TagOut, WorkspaceIn, WorkspaceOut

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.post("", response_model=WorkspaceOut, status_code=201)
def create_workspace(body: WorkspaceIn, db: Session = SessionDep):
    ws = Workspace(name=body.name, slug=body.slug)
    db.add(ws)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "slug already in use")
    db.refresh(ws)
    return ws


@router.get("", response_model=list[WorkspaceOut])
def list_workspaces(db: Session = SessionDep):
    return db.scalars(select(Workspace).order_by(Workspace.created_at)).all()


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


@router.post("/{workspace_id}/tags", response_model=TagOut, status_code=201)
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


@router.get("/{workspace_id}/tags", response_model=list[TagOut])
def list_tags(ws: Workspace = Depends(get_workspace), db: Session = SessionDep):
    return db.scalars(select(Tag).where(Tag.workspace_id == ws.id).order_by(Tag.name)).all()

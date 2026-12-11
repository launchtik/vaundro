import uuid

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Project, Workspace

SessionDep = Depends(get_session)


def get_workspace(workspace_id: uuid.UUID, db: Session = SessionDep) -> Workspace:
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(404, "workspace not found")
    return ws


def get_project(project_id: uuid.UUID, db: Session = SessionDep) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return project

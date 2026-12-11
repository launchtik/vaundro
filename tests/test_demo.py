"""python -m app.demo is safe to run twice: one demo project, no duplicate transcripts or quotes."""
from sqlalchemy import func, select

from app import demo
from app.db import SessionLocal
from app.models import Highlight, Project, Transcript, Workspace
from tests.conftest import MAIN_EMAIL


def _counts(project_id):
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == "demo"))
        projects = db.scalar(select(func.count()).select_from(Project).where(Project.workspace_id == ws.id))
        transcripts = db.scalar(select(func.count()).select_from(Transcript).where(Transcript.project_id == project_id))
        highlights = db.scalar(select(func.count()).select_from(Highlight).where(Highlight.project_id == project_id))
    return projects, transcripts, highlights


def test_demo_twice_reuses_project(client):
    first = demo.load(demo.DEFAULT_DIR, owner=MAIN_EMAIL)
    assert _counts(first.id) == (1, 6, 14)

    second = demo.load(demo.DEFAULT_DIR, owner=MAIN_EMAIL)
    assert second.id == first.id
    assert _counts(first.id) == (1, 6, 14)

    # the owner still sees exactly one demo project
    projects = client.get("/api/v1/workspaces").json()
    demo_ws = next(w for w in projects if w["slug"] == "demo")
    listed = client.get(f"/api/v1/workspaces/{demo_ws['id']}/projects").json()
    assert [p["name"] for p in listed] == ["Invoicing onboarding study"]

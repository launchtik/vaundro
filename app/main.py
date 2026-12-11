from fastapi import FastAPI
from sqlalchemy import text

from app.api import projects, workspaces
from app.config import get_settings
from app.db import engine

app = FastAPI(title=get_settings().app_name, version="0.0.1")
app.include_router(workspaces.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")


@app.get("/healthz")
def healthz():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}

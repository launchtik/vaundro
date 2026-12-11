from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import web
from app.ai.providers import AIError
from app.api import ai, projects, workspaces
from app.config import get_settings
from app.db import engine

app = FastAPI(title=get_settings().app_name, version="0.0.1")
app.include_router(workspaces.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")
app.include_router(ai.router, prefix="/api/v1")
app.include_router(web.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/healthz")
def healthz():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.exception_handler(AIError)
def ai_error(request: Request, exc: AIError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)

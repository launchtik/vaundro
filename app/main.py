from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import auth, web, web_auth
from app.ai.providers import AIError
from app.api import account, ai, projects, workspaces
from app.config import get_settings
from app.db import SessionLocal, engine

app = FastAPI(title=get_settings().app_name, version="0.0.1")
app.include_router(account.router, prefix="/api/v1")
app.include_router(workspaces.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")
app.include_router(ai.router, prefix="/api/v1")
app.include_router(web_auth.router)
app.include_router(web.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Refuse state-changing browser requests that come from another site (CSRF)."""
    if not auth.check_origin(request):
        return PlainTextResponse("Cross-site request refused: the Origin of this request is not this site. "
                                 "If Vaundro runs behind a proxy, set BASE_URL.", status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.get("/healthz")
def healthz():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.exception_handler(AIError)
def ai_error(request: Request, exc: AIError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


@app.exception_handler(web.LoginRequired)
def login_required(request: Request, exc: web.LoginRequired):
    with SessionLocal() as db:
        if not auth.user_count(db):
            return RedirectResponse("/setup", status_code=303)
    if request.method == "GET":
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse("/login" + ("" if nxt == "/" else f"?next={quote(nxt)}"), status_code=303)
    return RedirectResponse("/login", status_code=303)

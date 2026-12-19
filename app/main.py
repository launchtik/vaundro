from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import DataError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import (alerts, auth, backups, billing, bin_web, comments_web, decisions_web, demo_mode, flash, history_web,
                 mcp_server, ops_responses, ops_web, railway_audit, recycle_bin, report_settings_web, reports_web, search_web, share_web, portals_web, support_web,
                 usage_web, web, web_auth, social_login_web,
                 web_two_factor, web_workspace_rules)
from app import imports_web, org_web, roles_web
from app.integrations import report_schedule, web as integrations_web
from app import org_tokens_web, service_accounts_web  # step 80
from app import account_web, automations, automations_web, redaction_web, cross_web, digest, email_web, evidence_web, tag_rules_web, collections_web, ai_team_web, webhooks, webhooks_web
from app import scheduled_exports, scheduled_exports_web
from app import security_alerts, security_alerts_web  # noqa: F401 (security_alerts registers its session hooks)
from app import retention, retention_web
from app.ai import tag_suggest
from app import meaning, meaning_web, tag_suggest_web
from app.billing import notices as billing_notices
from app.billing import web as billing_web
from app.ai.providers import AIError
from app.api import account, ai, projects, workspaces
from app.config import get_settings
from app.transcription import jobs as transcription_jobs
from app.transcription import routes as transcription_routes
from app.db import SessionLocal, engine
from app import error_reports

error_reports.init("app")  # only when SENTRY_DSN is set (docs/error-reports.md); before the app is built



@asynccontextmanager
async def lifespan(app: FastAPI):
    railway_audit.start_background()  # only when RAILWAY_AUDIT_TOKEN is set
    backups.start_background()        # only when the BACKUP_* settings are set
    alerts.start_background()         # only when ALERT_EMAIL and email are set up
    demo_mode.start_background()      # only when DEMO_MODE=true
    transcription_jobs.start_background()  # only when TRANSCRIBE=app
    billing_notices.start_background()     # only when HOSTED=true and email is set up
    recycle_bin.start_background()         # unless BIN_DAYS=0
    digest.start_background()              # only when email is set up
    webhooks.start_background()            # sends webhook messages (not in demo mode)
    tag_suggest.start_background()         # AI tag suggestions queued for new interviews (not in demo mode)
    automations.start_background()         # AI work queued by automations (not in demo mode)
    meaning.start_background()             # vectors for search by meaning (not in demo mode)
    if not get_settings().demo_mode:
        scheduled_exports.start_background()  # app/scheduled_exports.py
        retention.start_background()          # app/retention.py
        report_schedule.start_background()    # app/integrations/report_schedule.py
    async with AsyncExitStack() as stack:
        if get_settings().mcp_http and not get_settings().demo_mode:  # MCP at /mcp (docs/mcp.md)
            mcp_app = mcp_server.web_app()
            await stack.enter_async_context(mcp_app.router.lifespan_context(mcp_app))
            mcp_server.web_mount.app = mcp_app
            stack.callback(setattr, mcp_server.web_mount, "app", None)
        yield
    transcription_jobs.stop_background()
    billing_notices.stop_background()
    digest.stop_background()
    webhooks.stop_background()
    tag_suggest.stop_background()
    automations.stop_background()
    meaning.stop_background()
    scheduled_exports.stop_background()
    retention.stop_background()
    report_schedule.stop_background()
    demo_mode.stop_background()
    railway_audit.stop_background()
    backups.stop_background()
    alerts.stop_background()
    recycle_bin.stop_background()


app = FastAPI(title=get_settings().app_name, version="0.1.0", lifespan=lifespan)
app.include_router(account.router, prefix="/api/v1")
app.include_router(workspaces.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")
app.include_router(ai.router, prefix="/api/v1")
app.include_router(cross_web.api_router, prefix="/api/v1")
app.include_router(evidence_web.api_router, prefix="/api/v1")
app.include_router(collections_web.api_router, prefix="/api/v1")
app.include_router(tag_suggest_web.api_router, prefix="/api/v1")
app.include_router(meaning_web.api_router, prefix="/api/v1")
app.include_router(transcription_routes.api_router, prefix="/api/v1")
app.include_router(redaction_web.api_router, prefix="/api/v1")
app.include_router(web_auth.router)
app.include_router(social_login_web.router)
app.include_router(web_two_factor.router)
app.include_router(web_workspace_rules.router)
app.include_router(web.router)
app.include_router(transcription_routes.router)
app.include_router(billing_web.router)
app.include_router(usage_web.router)
app.include_router(account_web.router)
app.include_router(reports_web.router)
app.include_router(webhooks_web.router)
app.include_router(integrations_web.router)
app.include_router(service_accounts_web.router)  # step 80
app.include_router(org_tokens_web.router)  # step 80
app.include_router(tag_rules_web.router)
app.include_router(automations_web.router)
app.include_router(redaction_web.router)
app.include_router(share_web.router)  # /s/{token}: shared reports
app.include_router(portals_web.router)  # step 78: /w/{slug}/portals and /portal
app.include_router(roles_web.router)  # step 74: project roles and custom roles
app.include_router(report_settings_web.router)
app.include_router(collections_web.router)
app.include_router(tag_suggest_web.router)
app.include_router(imports_web.router)
app.include_router(meaning_web.router)
app.include_router(ai_team_web.router)
app.include_router(security_alerts_web.router)
app.include_router(decisions_web.router)
app.include_router(cross_web.router)
app.include_router(evidence_web.router)
app.include_router(search_web.router)
app.include_router(comments_web.router)
app.include_router(bin_web.router)
app.include_router(history_web.router)  # also turns on version saving (app/versions.py)
app.include_router(email_web.router)
app.include_router(scheduled_exports_web.router)
app.include_router(retention_web.router)
app.include_router(ops_web.router)
app.include_router(org_web.router)
app.include_router(ops_responses.router)
app.include_router(support_web.router)  # /help, /support, /ops/support
app.add_route(mcp_server.WEB_PATH, mcp_server.web_mount, methods=["GET", "POST", "DELETE"],
              include_in_schema=False)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
# Added before same_origin_writes, which so wraps it: a cross-site post is refused before its size is looked at.
app.add_middleware(transcription_routes.UploadLimit)
app.add_middleware(alerts.ErrorCounter)  # counts server errors for ALERT_EMAIL (nothing else)


@app.exception_handler(auth.TwoFactorRequired)
async def two_factor_required(request: Request, exc: auth.TwoFactorRequired):
    """A member opened a workspace whose owners require two-factor sign-in, without it on: the browser goes to the
    account page to turn it on; the API and MCP get 403 with the same words."""
    if request.method == "GET" and "text/html" in request.headers.get("accept", "") \
            and not request.url.path.startswith("/api/"):
        return RedirectResponse("/account?" + flash.query(exc.detail) + "#two-factor", status_code=303)
    return await not_found_page(request, exc)  # a browser's form post gets the 403 page, the API its JSON


@app.exception_handler(StarletteHTTPException)
async def not_found_page(request: Request, exc: StarletteHTTPException):
    """A browser that opens a missing address gets a page, not the API's {"detail": ...} answer.
    The API, static files and every other error keep FastAPI's usual response."""
    browser_page = ("text/html" in request.headers.get("accept", "")
                    and not request.url.path.startswith(("/api/", "/static/")))
    if browser_page and exc.status_code == 404:
        return web.render_not_found(request)
    if browser_page and exc.status_code in (400, 403, 405, 409, 413, 422):
        return web.render_error(request, exc.status_code, exc.detail)
    return await http_exception_handler(request, exc)


@app.exception_handler(DataError)
async def nul_in_text(request: Request, exc: DataError):
    """Postgres text can't hold a NUL character: a form or API field with one is the sender's mistake (400), not a
    crash. The session is closed with the request, so nothing of that write is saved."""
    if "NUL" not in str(exc.orig):
        raise exc
    for name in ("user", "plan_state", "nav_projects"):  # rolled back with the session: the page shows without them
        setattr(request.state, name, None)
    return await not_found_page(request, StarletteHTTPException(400, "Text can't contain NUL characters (\\0)."))


@app.exception_handler(RequestValidationError)
async def invalid_form_page(request: Request, exc: RequestValidationError):
    """A browser form with a missing or malformed field gets a page; the API keeps its 422 JSON."""
    if "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/"):
        return web.render_error(request, 422, None)
    try:
        return await request_validation_exception_handler(request, exc)
    except UnicodeEncodeError:  # the input it echoes back holds a lone surrogate, which JSON can't carry as UTF-8
        errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)


# Scripts and styles only from this server: every page's scripts are files in /static (the transcript's tag list
# is a JSON data block, which CSP leaves alone). Inline style attributes stay allowed for tag colours (--c).
# form-action lists Polar because the checkout and billing forms redirect there after the post.
CSP = "; ".join((
    "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:",
    "media-src 'self' blob:", "font-src 'self'", "connect-src 'self'", "object-src 'none'", "base-uri 'self'",
    "frame-ancestors 'none'", "form-action 'self' https://polar.sh https://*.polar.sh",
))
PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Refuse state-changing browser requests that come from another site (CSRF)."""
    # Polar's and Resend's webhooks are server-to-server posts with no Origin; their signatures are checked instead.
    # /e takes vaundro.com's launch counts (an event name, nothing else; app/usage_web.py).
    # /email/stop/ is the unsubscribe link that mail apps post to (RFC 8058); it can only turn email off.
    if not (request.url.path in (billing_web.WEBHOOK_PATH, usage_web.BEACON_PATH, ops_responses.RESEND_WEBHOOK_PATH)
            or (request.method == "POST" and request.url.path.startswith(email_web.STOP_PREFIX))
            # Sign in with Apple posts its answer from appleid.apple.com; the state cookie protects it instead
            or (request.method == "POST" and request.url.path == social_login_web.APPLE_CALLBACK)
            or auth.check_origin(request)):
        return PlainTextResponse("Cross-site request refused: the Origin of this request is not this site. "
                                 "If Vaundro runs behind a proxy, set BASE_URL.", status_code=403)
    demo = demo_mode.enabled()
    if demo and demo_mode.blocked(request.method, request.url.path):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": demo_mode.BLOCKED_MESSAGE}, status_code=403)
        if request.method == "GET":
            return RedirectResponse("/", status_code=303)
        back = urlsplit(request.headers.get("referer") or "")
        to = back.path if back.netloc == request.url.netloc and back.path.startswith("/") else "/"
        return RedirectResponse(to + "?" + flash.query(demo_mode.BLOCKED_MESSAGE), status_code=303)
    response = await call_next(request)
    if demo or get_settings().staging:
        response.headers.setdefault("X-Robots-Tag", "noindex")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("Permissions-Policy", PERMISSIONS)
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if not request.url.path.startswith("/static/"):  # private pages must not come back from the cache after log out
        response.headers.setdefault("Cache-Control", "no-store")
    if request.url.scheme == "https":  # behind a TLS proxy this needs FORWARDED_ALLOW_IPS (see README)
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.get("/healthz")
def healthz():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.get("/healthz/railway-audit")
def healthz_railway_audit():
    """Whether copying Railway's audit log keeps working (times and counts only, no entries)."""
    with SessionLocal() as db:
        return railway_audit.status(db)


@app.get("/healthz/backup")
def healthz_backup():
    """Whether the nightly off-site copy keeps working (times and sizes only, nothing else)."""
    with SessionLocal() as db:
        return backups.status(db)


@app.get("/healthz/meaning")
def healthz_meaning():
    """Whether this server can search by meaning: pgvector, its tables and the built-in model (no data)."""
    with SessionLocal() as db:
        return meaning.server_status(db)


@app.exception_handler(AIError)
def ai_error(request: Request, exc: AIError):
    body = {"detail": exc.message}
    if exc.help:  # where the fixes are explained (app/help.py)
        body["help"] = exc.help
        body["help_url"] = f"/help#{exc.help}"
    return JSONResponse(body, status_code=exc.status)


@app.exception_handler(billing.PlanLocked)
def plan_locked(request: Request, exc: billing.PlanLocked):
    """A change to a workspace that is read-only because of its plan (hosted servers only)."""
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.message}, status_code=402)
    back = urlsplit(request.headers.get("referer") or "")
    to = back.path if back.netloc == request.url.netloc and back.path.startswith("/") else f"/w/{exc.ws.slug}"
    return RedirectResponse(to + "?" + flash.query("Not saved. " + exc.message), status_code=303)


@app.exception_handler(billing.FeatureLocked)
def feature_locked(request: Request, exc: billing.FeatureLocked):
    """A feature the workspace's plan doesn't include (hosted servers only; self-hosted installs have them all)."""
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.message, "feature": exc.feature,
                             "plans": [p.key for p in billing.plans_with(exc.feature)]}, status_code=402)
    if request.method == "GET":
        return web._render(request, "error.html", status_code=402, heading="Not on this workspace's plan",
                           message=exc.message, billing_url=f"/w/{exc.ws.slug}/billing")
    back = urlsplit(request.headers.get("referer") or "")
    to = back.path if back.netloc == request.url.netloc and back.path.startswith("/") else f"/w/{exc.ws.slug}"
    return RedirectResponse(to + "?" + flash.query("Not saved. " + exc.message), status_code=303)


@app.exception_handler(web.EmailNotConfirmed)
def email_not_confirmed(request: Request, exc: web.EmailNotConfirmed):
    return RedirectResponse("/confirm-email", status_code=303)


@app.exception_handler(web.TermsNotAccepted)
def terms_not_accepted(request: Request, exc: web.TermsNotAccepted):
    return RedirectResponse("/terms/accept", status_code=303)


@app.exception_handler(web.LoginRequired)
def login_required(request: Request, exc: web.LoginRequired):
    with SessionLocal() as db:
        if not demo_mode.enabled() and not auth.user_count(db):
            return RedirectResponse("/setup", status_code=303)
    params = []
    if request.method == "GET":
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    else:  # a form sent after the session ended: come back to the page it was sent from
        ref = urlsplit(request.headers.get("referer") or "")
        nxt = (ref.path or "/") + (f"?{ref.query}" if ref.query else "")
        if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
            nxt = "/"
    if nxt != "/":
        params.append(f"next={quote(nxt)}")
    if getattr(request.state, "session_ended", False):
        if demo_mode.enabled():
            hours = get_settings().demo_ttl_hours
            msg = (f"Your demo session ended. Demo copies are deleted {hours} hour{'' if hours == 1 else 's'} "
                   "after they were opened. Start a new demo below.")
        else:
            msg = "You were signed out because your session expired or was idle too long. Log in again."
        if request.method != "GET":
            msg += " What you just sent was not saved."
        params.append(flash.query(msg))
    resp = RedirectResponse("/login" + ("?" + "&".join(params) if params else ""), status_code=303)
    if getattr(request.state, "session_ended", False):
        auth.clear_session_cookie(resp)
    return resp

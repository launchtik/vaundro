"""Owners' integrations page: /w/{slug}/integrations (app/integrations/). Not in the demo.

Everything that turns sending on needs the "integrations" plan feature; turning a connection off or removing it
never does. Every change is in the activity log.
"""
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import audit, auth, billing, imports, mail, webhooks
from app.api.deps import SessionDep
from app.config import get_settings
from app.integrations import FEATURE, drive, notion, report_schedule, slack
from app.models import User, WebhookEndpoint, Workspace
from app.web import WebUser, _import_items, _project, _redirect, _render, _uuid, _ws, templates

router = APIRouter(include_in_schema=False)
templates.env.globals["drive_on"] = drive.enabled


def _owner_ws(request: Request, db: Session, slug: str) -> Workspace:
    if get_settings().demo_mode:
        raise HTTPException(404, "not found")
    return _ws(request, db, slug, "owner")


def _require(request: Request, db: Session, ws: Workspace) -> None:
    billing.require(db, ws, FEATURE, getattr(request.state, "plan_state", None))


def _here(ws: Workspace, frag: str = "slack") -> str:
    return f"/w/{ws.slug}/integrations#{frag}"


def _page(request: Request, db: Session, ws: Workspace, **ctx) -> HTMLResponse:
    from app.ai.keys import available
    st = getattr(request.state, "plan_state", None)
    conns = slack.connections(db, ws.id)
    last = {c.id: (webhooks.deliveries(db, c.id, 1) or [None])[0] for c in conns}
    return _render(request, "integrations.html", ws=ws, slack_conns=conns, slack_last=last,
                   report_schedules=report_schedule.schedules(db, ws), all_reports=report_schedule.reports(db, ws),
                   every=report_schedule.EVERY, audiences=report_schedule.AUDIENCE, mail_on=mail.enabled(),
                   slack_events=slack.EVENTS, slack_max=slack.MAX_CONNECTIONS,
                   allowed=billing.allows(db, ws, FEATURE, st), problem=billing.feature_problem(db, ws, FEATURE, st),
                   notion=notion.setting(db, ws), drive_on=drive.enabled(), secret_ok=available(), **ctx)


@router.get("/w/{slug}/integrations", response_class=HTMLResponse)
def integrations_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _page(request, db, _owner_ws(request, db, slug))


@router.post("/w/{slug}/integrations/slack", response_class=HTMLResponse)
async def slack_add(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    _require(request, db, ws)
    form = await request.form()
    try:
        ep = slack.create(db, ws, user.id, str(form.get("url", "")), form.getlist("events"),
                          str(form.get("description", "")), form.get("include_quotes") == "on",
                          form.get("include_private") == "on")
    except webhooks.WebhookError as e:
        return _page(request, db, ws, slack_error=str(e), slack_form=form)
    audit.record(db, "integration.slack_added", request=request, actor=user, workspace_id=ws.id, target=ep.url,
                 events=", ".join(ep.events), quotes="yes" if ep.include_quotes else "no",
                 private_projects="yes" if ep.include_private else "no")
    db.commit()
    return _redirect(_here(ws), "Slack channel added. Send a test to see a message arrive.")


@router.post("/w/{slug}/integrations/slack/{conn_id}/{action}")
def slack_action(slug: str, conn_id: str, action: str, request: Request, user: User = WebUser,
                 db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    ep = db.get(WebhookEndpoint, _uuid(conn_id))
    if ep is None or ep.workspace_id != ws.id or ep.kind != "slack":
        raise HTTPException(404, "not found")
    if action == "off":
        if ep.enabled:
            webhooks.set_enabled(ep, False)
            audit.record(db, "integration.slack_off", request=request, actor=user, workspace_id=ws.id, target=ep.url)
            db.commit()
        return _redirect(_here(ws), "Turned off. Nothing is posted to that channel until you turn it on again.")
    if action == "delete":
        audit.record(db, "integration.slack_removed", request=request, actor=user, workspace_id=ws.id, target=ep.url)
        db.delete(ep)
        db.commit()
        return _redirect(_here(ws), "Slack channel removed.")
    if action not in ("on", "test"):
        raise HTTPException(404, "not found")
    _require(request, db, ws)
    if action == "on":
        if not ep.enabled:
            webhooks.set_enabled(ep, True)
            audit.record(db, "integration.slack_on", request=request, actor=user, workspace_id=ws.id, target=ep.url)
            db.commit()
        return _redirect(_here(ws), "Turned on. New events are posted to that channel.")
    d = webhooks.send_test(db, ep, ws)
    audit.record(db, "integration.slack_test", request=request, actor=user, workspace_id=ws.id, target=ep.url,
                 result="accepted" if d.status == "sent" else (d.last_error or "failed"))
    db.commit()
    if d.status == "sent":
        return _redirect(_here(ws), "Test posted. Look for it in the Slack channel.")
    return _redirect(_here(ws), f"The test didn't get through. {d.last_error}")


@router.post("/w/{slug}/integrations/reports")
async def report_schedule_set(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    _require(request, db, ws)
    form = await request.form()
    found = report_schedule.report_in(db, ws, _uuid(str(form.get("report_id", ""))))
    if found is None:
        raise HTTPException(404, "report not found")
    try:
        report_schedule.set_schedule(db, ws, found[0], str(form.get("every", "")), str(form.get("audience", "")),
                                     user, request)
    except ValueError:
        raise HTTPException(400, "Choose how often and who gets it.")
    db.commit()
    return _redirect(_here(ws, "reports"), "Report scheduled. The first email goes out at the next 03:00 UTC.")


@router.post("/w/{slug}/integrations/reports/{report_id}/off")
def report_schedule_off(slug: str, report_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    found = report_schedule.report_in(db, ws, _uuid(report_id))
    if found is None:
        raise HTTPException(404, "report not found")
    report_schedule.set_schedule(db, ws, found[0], None, "", user, request)
    db.commit()
    return _redirect(_here(ws, "reports"), "Schedule removed. No more emails for that report.")


@router.post("/w/{slug}/integrations/notion", response_class=HTMLResponse)
async def notion_save(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    _require(request, db, ws)
    form = await request.form()
    try:
        notion.save(db, ws, str(form.get("token", "")), str(form.get("parent", "")), user, request)
    except notion.NotionError as e:
        return _page(request, db, ws, notion_error=str(e))
    db.commit()
    return _redirect(_here(ws, "notion"), "Notion connected. Export a report from its page.")


@router.post("/w/{slug}/integrations/notion/remove")
def notion_remove(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    notion.remove(db, ws, user, request)
    db.commit()
    return _redirect(_here(ws, "notion"), "Notion disconnected. The saved token is deleted.")


@router.post("/p/{project_id}/r/{report_id}/notion")
def notion_export(project_id: str, report_id: str, request: Request, user: User = WebUser,
                  db: Session = SessionDep):
    if get_settings().demo_mode:
        raise HTTPException(404, "not found")
    p, ws = _project(request, db, _uuid(project_id), "owner")
    from app import reports
    r = reports.get(db, p.id, _uuid(report_id))
    if r is None:
        raise HTTPException(404, "report not found")
    _require(request, db, ws)
    here = f"/p/{p.id}/r/{r.id}"
    try:
        url = notion.export(db, ws, p, r, user, get_settings().base_url or str(request.base_url), request)
    except notion.NotionError as e:
        return _redirect(here, f"Not exported to Notion. {e}")
    db.commit()
    return _redirect(here, f"Exported to Notion: {url}" if url else "Exported to Notion.")


# --- Google Drive import: a project's editors, while the server has a Google OAuth client ------------------------

def _drive_project(request: Request, db: Session, project_id: str):
    if not drive.enabled() or get_settings().demo_mode:
        raise HTTPException(404, "not found")
    p, ws = _project(request, db, _uuid(project_id), "editor")
    _require(request, db, ws)
    return p, ws


@router.get("/p/{project_id}/drive", response_class=HTMLResponse)
def drive_page(project_id: str, request: Request, q: str = "", user: User = WebUser, db: Session = SessionDep):
    p, ws = _drive_project(request, db, project_id)
    token = drive.token_from(request.cookies.get(drive.COOKIE), user.id)
    if token is None:
        state = drive.new_state()
        resp = RedirectResponse(drive.auth_url(state, str(request.base_url)), status_code=303)
        resp.set_cookie(drive.STATE_COOKIE, f"{state}.{p.id}", max_age=600, httponly=True, samesite="lax",
                        secure=auth._cookie_secure(request), path=drive.CALLBACK)
        return resp
    try:
        found, error = drive.files(token, q), None
    except drive.DriveError as e:
        found, error = [], str(e)
    return _render(request, "drive_import.html", ws=ws, project=p, files=found, q=q, error=error,
                   max_files=drive.MAX_FILES)


@router.get(drive.CALLBACK)
def drive_callback(request: Request, code: str = "", state: str = "", user: User = WebUser,
                   db: Session = SessionDep):
    if not drive.enabled():
        raise HTTPException(404, "not found")
    want, _, pid = (request.cookies.get(drive.STATE_COOKIE) or "").partition(".")
    if not want or not state or not secrets.compare_digest(want, state):
        raise HTTPException(400, "This Google sign-in link has expired. Start the Drive import again.")
    p, _ = _drive_project(request, db, pid)
    if not code:
        return _redirect(f"/p/{p.id}", "Google Drive wasn't connected.")
    try:
        token = drive.exchange(code, str(request.base_url))
    except drive.DriveError as e:
        return _redirect(f"/p/{p.id}", str(e))
    resp = RedirectResponse(f"/p/{p.id}/drive", status_code=303)
    resp.delete_cookie(drive.STATE_COOKIE, path=drive.CALLBACK)
    resp.set_cookie(drive.COOKIE, drive.cookie_value(token, user.id), max_age=drive.TOKEN_SECONDS, httponly=True,
                    samesite="lax", secure=auth._cookie_secure(request), path="/p/")
    return resp


@router.post("/p/{project_id}/drive")
async def drive_import(project_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _drive_project(request, db, project_id)
    token = drive.token_from(request.cookies.get(drive.COOKIE), user.id)
    if token is None:
        return _redirect(f"/p/{p.id}/drive")
    form = await request.form()
    ids = [str(i) for i in form.getlist("file")][:drive.MAX_FILES + 1]
    if not ids:
        return _redirect(f"/p/{p.id}/drive", "Choose at least one file.")
    if len(ids) > drive.MAX_FILES:
        return _redirect(f"/p/{p.id}/drive", f"Choose up to {drive.MAX_FILES} files at a time.")
    items = []
    for fid in ids:
        try:
            name, data = drive.download(token, fid)
        except drive.DriveError as e:
            return _redirect(f"/p/{p.id}/drive", f"Nothing imported. {e}")
        items.append(imports.read(len(items), name, data))
    audit.record(db, "integration.drive_import", request=request, actor=user, workspace_id=ws.id, target=p.name,
                 files=len(items))
    return _import_items(db, p, user, items, form.get("preview") == "1")

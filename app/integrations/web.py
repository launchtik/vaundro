"""Owners' integrations page: /w/{slug}/integrations (app/integrations/). Not in the demo.

Everything that turns sending on needs the "integrations" plan feature; turning a connection off or removing it
never does. Every change is in the activity log.
"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, billing, mail, webhooks
from app.api.deps import SessionDep
from app.config import get_settings
from app.integrations import FEATURE, notion, report_schedule, slack
from app.models import User, WebhookEndpoint, Workspace
from app.web import WebUser, _project, _redirect, _render, _uuid, _ws

router = APIRouter(include_in_schema=False)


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
                   notion=notion.setting(db, ws), secret_ok=available(), **ctx)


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

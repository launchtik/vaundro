"""Workspace owners' webhook pages (app/webhooks.py): /w/{slug}/webhooks and one address's page with its log.

Owners only, like the AI key: a webhook sends the workspace's activity to another server. Everything that turns
sending on needs the "webhooks" plan feature; turning an address off or removing it never does. Not in the demo.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, billing, webhooks
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import User, WebhookDelivery, WebhookEndpoint, Workspace
from app.web import WebUser, _redirect, _render, _uuid, _ws

router = APIRouter(include_in_schema=False)


def _owner_ws(request: Request, db: Session, slug: str) -> Workspace:
    if get_settings().demo_mode:
        raise HTTPException(404, "not found")
    return _ws(request, db, slug, "owner")


def _endpoint(db: Session, ws: Workspace, endpoint_id: str) -> WebhookEndpoint:
    ep = db.get(WebhookEndpoint, _uuid(endpoint_id))
    if ep is None or ep.workspace_id != ws.id or ep.kind != "webhook":
        raise HTTPException(404, "webhook not found")
    return ep


def _require(request: Request, db: Session, ws: Workspace) -> None:
    billing.require(db, ws, webhooks.FEATURE, getattr(request.state, "plan_state", None))


def _list_page(request: Request, db: Session, ws: Workspace, **ctx) -> HTMLResponse:
    from app.ai.keys import available
    st = getattr(request.state, "plan_state", None)
    eps = webhooks.endpoints(db, ws.id)
    return _render(request, "webhooks.html", ws=ws, endpoints=eps, events=webhooks.EVENTS,
                   allowed=billing.allows(db, ws, webhooks.FEATURE, st),
                   problem=billing.feature_problem(db, ws, webhooks.FEATURE, st), secret_ok=available(),
                   max_endpoints=webhooks.MAX_ENDPOINTS, private_ok=webhooks.private_allowed(), **ctx)


def _endpoint_page(request: Request, db: Session, ws: Workspace, ep: WebhookEndpoint, **ctx) -> HTMLResponse:
    st = getattr(request.state, "plan_state", None)
    return _render(request, "webhook.html", ws=ws, ep=ep, events=webhooks.EVENTS,
                   log=webhooks.deliveries(db, ep.id), allowed=billing.allows(db, ws, webhooks.FEATURE, st),
                   problem=billing.feature_problem(db, ws, webhooks.FEATURE, st), keep_days=webhooks.KEEP_DAYS,
                   retries=len(webhooks.RETRY_AFTER), disable_after=webhooks.DISABLE_AFTER, **ctx)


def _here(ws: Workspace, ep: WebhookEndpoint, frag: str = "") -> str:
    return f"/w/{ws.slug}/webhooks/{ep.id}" + (f"#{frag}" if frag else "")


@router.get("/w/{slug}/webhooks", response_class=HTMLResponse)
def webhook_list(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _list_page(request, db, _owner_ws(request, db, slug))


@router.post("/w/{slug}/webhooks", response_class=HTMLResponse)
async def webhook_add(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    _require(request, db, ws)
    form = await request.form()
    try:
        ep, secret = webhooks.create(db, ws, user.id, str(form.get("url", "")), form.getlist("events"),
                                     str(form.get("description", "")), form.get("include_quotes") == "on",
                                     form.get("include_private") == "on")
    except webhooks.WebhookError as e:
        return _list_page(request, db, ws, error=str(e), form=form)
    audit.record(db, "webhook.created", request=request, actor=user, workspace_id=ws.id, target=ep.url,
                 events=", ".join(ep.events), quotes="yes" if ep.include_quotes else "no",
                 private_projects="yes" if ep.include_private else "no")
    db.commit()
    return _endpoint_page(request, db, ws, ep, new_secret=secret, msg="Webhook address added.")


@router.get("/w/{slug}/webhooks/{endpoint_id}", response_class=HTMLResponse)
def webhook_page(slug: str, endpoint_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    return _endpoint_page(request, db, ws, _endpoint(db, ws, endpoint_id))


@router.post("/w/{slug}/webhooks/{endpoint_id}/edit", response_class=HTMLResponse)
async def webhook_edit(slug: str, endpoint_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    ep = _endpoint(db, ws, endpoint_id)
    _require(request, db, ws)
    form = await request.form()
    try:
        url = webhooks.check_url(str(form.get("url", "")))
        if url != ep.url:
            webhooks.check_reachable(url)
        events = webhooks.clean_events(form.getlist("events"), db, ws)
    except webhooks.WebhookError as e:
        return _endpoint_page(request, db, ws, ep, error=str(e))
    changes = []
    new = dict(url=url, events=events, description=" ".join(str(form.get("description", "")).split())[:200] or None,
               include_quotes=form.get("include_quotes") == "on", include_private=form.get("include_private") == "on")
    for k, v in new.items():
        if getattr(ep, k) != v:
            changes.append(k.replace("_", " "))
            setattr(ep, k, v)
    if not changes:
        return _redirect(_here(ws, ep, "settings"), "Saved. Nothing changed.")
    ep.updated_at = webhooks.now()
    audit.record(db, "webhook.changed", request=request, actor=user, workspace_id=ws.id, target=ep.url,
                 changed=", ".join(changes), events=", ".join(ep.events),
                 quotes="yes" if ep.include_quotes else "no", private_projects="yes" if ep.include_private else "no")
    db.commit()
    return _redirect(_here(ws, ep, "settings"), "Saved.")


@router.post("/w/{slug}/webhooks/{endpoint_id}/{action}", response_class=HTMLResponse)
async def webhook_action(slug: str, endpoint_id: str, action: str, request: Request, user: User = WebUser,
                         db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    ep = _endpoint(db, ws, endpoint_id)
    if action == "off":
        if ep.enabled:
            webhooks.set_enabled(ep, False)
            audit.record(db, "webhook.turned_off", request=request, actor=user, workspace_id=ws.id, target=ep.url)
            db.commit()
        return _redirect(_here(ws, ep), "Turned off. Nothing is sent to this address until you turn it on again.")
    if action == "delete":
        audit.record(db, "webhook.deleted", request=request, actor=user, workspace_id=ws.id, target=ep.url)
        db.delete(ep)
        db.commit()
        return _redirect(f"/w/{ws.slug}/webhooks", "Webhook address removed, with its delivery log.")
    if action not in ("on", "rotate", "test"):
        raise HTTPException(404, "not found")
    _require(request, db, ws)
    if action == "on":
        if not ep.enabled:
            try:
                webhooks.check_reachable(ep.url)
            except webhooks.WebhookError as e:
                return _redirect(_here(ws, ep), f"Not turned on. {e}")
            webhooks.set_enabled(ep, True)
            audit.record(db, "webhook.turned_on", request=request, actor=user, workspace_id=ws.id, target=ep.url)
            db.commit()
        return _redirect(_here(ws, ep), "Turned on. New events go to this address.")
    if action == "rotate":
        secret = webhooks.rotate(ep)
        audit.record(db, "webhook.secret_replaced", request=request, actor=user, workspace_id=ws.id, target=ep.url)
        db.commit()
        return _endpoint_page(request, db, ws, ep, new_secret=secret,
                              msg="New secret made. The old one stopped working just now.")
    d = webhooks.send_test(db, ep, ws)
    audit.record(db, "webhook.test_sent", request=request, actor=user, workspace_id=ws.id, target=ep.url,
                 result="accepted" if d.status == "sent" else (d.last_error or "failed"))
    db.commit()
    if d.status == "sent":
        return _redirect(_here(ws, ep, "log"), f"Test sent. The address answered {d.last_status}.")
    return _redirect(_here(ws, ep, "log"), f"The test didn't get through. {d.last_error}")


@router.post("/w/{slug}/webhooks/{endpoint_id}/deliveries/{delivery_id}/resend")
def webhook_resend(slug: str, endpoint_id: str, delivery_id: str, request: Request, user: User = WebUser,
                   db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    ep = _endpoint(db, ws, endpoint_id)
    _require(request, db, ws)
    d = db.get(WebhookDelivery, _uuid(delivery_id))
    if d is None or d.endpoint_id != ep.id or d.is_test:
        raise HTTPException(404, "delivery not found")
    if d.status != "failed":
        return _redirect(_here(ws, ep, "log"))
    if not ep.enabled:
        return _redirect(_here(ws, ep, "log"), "Turn the address on first, then send it again.")
    webhooks.resend(db, d)
    db.commit()
    return _redirect(_here(ws, ep, "log"), "It goes out again within a minute.")

"""Workspace owners' automations page (app/automations.py): /w/{slug}/automations.

Owners only, like webhooks: automations spend the workspace's AI key and send notices to its people. Non-members
get 404, editors and viewers 403. Turning an automation on needs the "automations" plan feature; turning one off
never does, even when the plan has made the workspace read-only. Not in the demo. Every change is audited.
"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, automations, billing, notify_email
from app import digest as digest_mod
from app.ai.providers import workspace_configured
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import Tag, User, Workspace, WorkspaceAISettings
from app.web import WebUser, _hidden, _redirect, _render, _visible_tags, _ws

router = APIRouter(include_in_schema=False)

def _owner_ws(request: Request, db: Session, slug: str) -> Workspace:
    if get_settings().demo_mode:
        raise HTTPException(404, "not found")
    return _ws(request, db, slug, "owner")


def _page(request: Request, db: Session, ws: Workspace, *, form: dict | None = None, error: str | None = None,
          status_code: int = 200) -> HTMLResponse:
    st = getattr(request.state, "plan_state", None)
    s = automations.settings(db, ws.id)
    tags = _visible_tags(request, db, ws, select(Tag).where(Tag.workspace_id == ws.id))
    digest = notify_email.workspace_settings(db, ws.id)
    ai = db.get(WorkspaceAISettings, ws.id)
    return _render(request, "automations.html", status_code=status_code, ws=ws, s=s, form=form, error=error,
                   tags=tags, members=automations.members(db, ws), audiences=automations.AUDIENCES,
                   has_ai=workspace_configured(ai), ai_tag_suggestions=ws.ai_tag_suggestions,
                   allowed=billing.allows(db, ws, automations.FEATURE, st),
                   problem=billing.feature_problem(db, ws, automations.FEATURE, st),
                   digest=digest, digest_day=digest_mod.WEEKDAYS[digest.digest_weekday % 7],
                   digest_allowed=billing.allows(db, ws, "digest", st),
                   runs=automations.recent_runs(db, ws.id, _hidden(request, db, ws)),
                   threshold_min=automations.THRESHOLD_MIN, threshold_max=automations.THRESHOLD_MAX)


def _name(db: Session, field: str, value) -> str:
    """A setting's value as the activity log shows it: on/off, a tag's or a person's name, a number."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if value is None:
        return "none"
    if field == "urgent_tag_id":
        tag = db.get(Tag, value)
        return tag.name if tag else "a deleted tag"
    if field.endswith("_person"):
        u = db.get(User, value)
        return u.email if u else "a former member"
    return str(value)


@router.get("/w/{slug}/automations", response_class=HTMLResponse)
def automations_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _page(request, db, _owner_ws(request, db, slug))


@router.post("/w/{slug}/automations", response_class=HTMLResponse)
async def automations_save(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    form = {k: str(v) for k, v in (await request.form()).items()}
    try:
        changes = automations.save(db, ws, user, form)
    except automations.AutomationError as e:
        db.rollback()
        return _page(request, db, ws, form=form, error=str(e), status_code=400)
    if not changes:
        return _redirect(f"/w/{ws.slug}/automations", "Saved. Nothing changed.")
    audit.record(db, "automations.changed", request=request, actor=user, workspace_id=ws.id,
                 changes="; ".join(f"{automations.SWITCHES.get(c.field, c.field)}: {_name(db, c.field, c.old)} → "
                                   f"{_name(db, c.field, c.new)}" for c in changes)[:1000])
    db.commit()
    s = automations.settings(db, ws.id)
    note = "Automations saved."
    if any(getattr(s, k) for k in automations.AI_SWITCHES) and not automations.has_own_ai(db, ws.id):
        note += " The AI automations wait for this workspace's own AI key: add it in AI settings."
    return _redirect(f"/w/{ws.slug}/automations", note)


@router.post("/w/{slug}/automations/{key}/off", response_class=HTMLResponse)
def automation_off(slug: str, key: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    if key not in automations.SWITCHES:
        raise HTTPException(404, "not found")
    if automations.turn_off(db, ws, user, key):
        audit.record(db, "automations.turned_off", request=request, actor=user, workspace_id=ws.id,
                     target=automations.SWITCHES[key])
        db.commit()
    return _redirect(f"/w/{ws.slug}/automations", f"{automations.SWITCHES[key]} is off.")

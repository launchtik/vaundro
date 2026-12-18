"""Owners' security alerts page (app/security_alerts.py): /w/{slug}/security-alerts.

Owners only (non-members 404, others 403), not in the demo. Seeing past alerts and turning alerts off never need the
plan; saving them on does. Every change is audited.
"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, billing, security_alerts
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import User, Workspace
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)


def _owner_ws(request: Request, db: Session, slug: str) -> Workspace:
    if get_settings().demo_mode:
        raise HTTPException(404, "not found")
    return _ws(request, db, slug, "owner")


def _page(request: Request, db: Session, ws: Workspace, *, form: dict | None = None, error: str | None = None,
          status_code: int = 200) -> HTMLResponse:
    st = getattr(request.state, "plan_state", None)
    s = security_alerts.settings(db, ws.id)
    return _render(request, "security_alerts.html", status_code=status_code, ws=ws, s=s, form=form, error=error,
                   alerts=[(a, security_alerts.KINDS[a.kind], security_alerts.describe(a))
                           for a in security_alerts.recent(db, ws.id)],
                   limits=security_alerts.LIMITS, sign_in_domains=ws.email_domains or "",
                   allowed=billing.allows(db, ws, security_alerts.FEATURE, st),
                   problem=billing.feature_problem(db, ws, security_alerts.FEATURE, st))


@router.get("/w/{slug}/security-alerts", response_class=HTMLResponse)
def page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _page(request, db, _owner_ws(request, db, slug))


@router.post("/w/{slug}/security-alerts", response_class=HTMLResponse)
async def save(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner_ws(request, db, slug)
    form = {k: str(v) for k, v in (await request.form()).items()}
    if form.get("turned_on") == "on":  # turning alerts off is always allowed
        billing.require(db, ws, security_alerts.FEATURE, getattr(request.state, "plan_state", None))
    try:
        changes = security_alerts.save(db, ws, user, form)
    except security_alerts.SettingsError as e:
        db.rollback()
        return _page(request, db, ws, form=form, error=str(e), status_code=400)
    if not changes:
        return _redirect(f"/w/{ws.slug}/security-alerts", "Saved. Nothing changed.")
    audit.record(db, "security_alerts.changed", request=request, actor=user, workspace_id=ws.id,
                 changes="; ".join(changes)[:1000])
    db.commit()
    return _redirect(f"/w/{ws.slug}/security-alerts", "Saved.")

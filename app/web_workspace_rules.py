"""Workspace settings: the owner's sign-in rules (app/workspace_rules.py)."""
from fastapi import APIRouter, Form, Request
from sqlalchemy.orm import Session

from app import audit, billing, two_factor, workspace_rules
from app.api.deps import SessionDep
from app.models import User
from app.web import WebUser, _redirect, _ws

router = APIRouter(include_in_schema=False)


def _back(slug: str) -> str:
    return f"/w/{slug}/settings#sign-in-rules"


@router.post("/w/{slug}/settings/two-factor")
def require_two_factor(slug: str, request: Request, require: str = Form(""), user: User = WebUser,
                       db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    if require != "on":
        if ws.require_two_factor:
            ws.require_two_factor = False
            audit.record(db, "workspace.two_factor_not_required", request=request, actor=user, workspace_id=ws.id,
                         target=ws.name)
            db.commit()
        return _redirect(_back(slug), "Two-factor sign-in is no longer required here.")
    if ws.require_two_factor:
        return _redirect(_back(slug))
    billing.require(db, ws, "workspace_rules", getattr(request.state, "plan_state", None))
    if not two_factor.can_set_up():
        return _redirect(_back(slug), "Two-factor sign-in needs SECRET_KEY set on this server.")
    if not two_factor.is_on(user):  # so turning the rule on never shuts out the owner turning it on
        return _redirect(_back(slug), "Turn on two-factor sign-in for your own account first, under Account.")
    without = workspace_rules.members_without_two_factor(db, ws)
    ws.require_two_factor = True
    audit.record(db, "workspace.two_factor_required", request=request, actor=user, workspace_id=ws.id,
                 target=ws.name, members_without=len(without))
    db.commit()
    msg = "Members now need two-factor sign-in to open this workspace."
    if without:
        msg += (f" {len(without)} member{'s' if len(without) != 1 else ''} can't open it until they turn it on.")
    return _redirect(_back(slug), msg)


@router.post("/w/{slug}/settings/email-domains")
def email_domains(slug: str, request: Request, domains: str = Form(""), user: User = WebUser,
                  db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    try:
        new = workspace_rules.parse_domains(domains)
    except ValueError as e:
        return _redirect(_back(slug), f"Not saved. {e}")
    if new == workspace_rules.domains(ws):
        return _redirect(_back(slug), "Saved. Nothing changed.")
    if new:  # turning the limit off is always allowed, as is every way of making a rule less strict
        billing.require(db, ws, "workspace_rules", getattr(request.state, "plan_state", None))
    old = workspace_rules.domains(ws)
    ws.email_domains = " ".join(new) or None
    audit.record(db, "workspace.email_domains_changed", request=request, actor=user, workspace_id=ws.id,
                 target=ws.name, old=" ".join(old) or "anyone", new=" ".join(new) or "anyone")
    db.commit()
    if not new:
        return _redirect(_back(slug), "Saved. Anyone you invite can join.")
    outside = workspace_rules.members_outside_domains(db, ws)
    msg = f"Saved. Only addresses at {', '.join(new)} can join."
    if outside:
        msg += f" {len(outside)} current member{'s' if len(outside) != 1 else ''} {'are' if len(outside) != 1 else 'is'} outside them."
    return _redirect(_back(slug), msg)

"""Retention rules page, /w/{slug}/retention (app/retention.py). Owners only."""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app import billing, retention
from app.api.deps import SessionDep
from app.models import Project, User
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)


@router.get("/w/{slug}/retention", response_class=HTMLResponse)
def retention_page(slug: str, request: Request, user: User = WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "owner")
    st = getattr(request.state, "plan_state", None)
    r = retention.rule(db, ws)
    p = retention.plan(db, ws, r) if r else None
    projects = dict(db.execute(select(Project.id, Project.name).where(Project.workspace_id == ws.id)).all())
    return _render(request, "retention.html", ws=ws, r=r, plan=p, projects=projects, actions=retention.ACTIONS,
                   allowed=billing.allows(db, ws, retention.FEATURE, st), max_months=retention.MAX_MONTHS,
                   notice_days=retention.NOTICE.days)


@router.post("/w/{slug}/retention")
def retention_save(slug: str, request: Request, months: str = Form(""), action: str = Form("off"),
                   user: User = WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "owner")
    back = f"/w/{ws.slug}/retention"
    if action == "off":
        retention.set_rule(db, ws, None, None, user, request)
        db.commit()
        return _redirect(back, "Retention rule off. Any archived interviews are back in their projects.")
    try:
        n = int(months)
    except ValueError:
        n = 0
    if action not in retention.ACTIONS or not 1 <= n <= retention.MAX_MONTHS:
        raise HTTPException(422, f"choose archive, delete or off, and 1 to {retention.MAX_MONTHS} months")
    billing.require(db, ws, retention.FEATURE, getattr(request.state, "plan_state", None))
    retention.set_rule(db, ws, n, action, user, request)
    db.commit()
    return _redirect(back, "Saved. The rule runs once a day; the list below shows what the next run does.")

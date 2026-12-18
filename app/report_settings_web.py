"""Pages for branded reports (app/report_branding.py) and approval before publishing (app/report_review.py).

- ``/w/{slug}/settings/report-branding``: owners save the logo, colour and footer (section on the settings page).
- ``/w/{slug}/settings/report-approval``: owners turn approval on or off and name reviewers.
- ``/p/{id}/r/{rid}/approve`` and ``/withdraw``: a named reviewer who can see the project approves the report as it
  is now, or takes the approval back.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import audit, billing, report_branding, report_review, reports
from app.api.deps import SessionDep
from app.models import ReportReviewer, ReportSettings, User, WorkspaceMember
from app.web import WebUser, _project, _redirect, _ws

router = APIRouter(include_in_schema=False)


def settings_context(request: Request, db: Session, ws) -> dict:
    """What the workspace settings page shows in its "Report branding" and "Report approval" sections."""
    st = getattr(request.state, "plan_state", None)
    s = report_branding.settings(db, ws.id)
    members = db.scalars(select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                         .where(WorkspaceMember.workspace_id == ws.id).order_by(User.name, User.email)).all()
    brand = report_branding.Brand(s.logo, s.logo_type, s.brand_color, s.footer) if s else None
    return {"brand": brand, "brand_ok": billing.allows(db, ws, report_branding.FEATURE, st),
            "approval_on": bool(s and s.approval_on), "approval_ok": billing.allows(db, ws, report_review.FEATURE, st),
            "review_members": members, "reviewer_ids": {u.id for u in report_review.reviewers(db, ws.id)}}


def _row(db: Session, ws, user: User) -> ReportSettings:
    s = db.get(ReportSettings, ws.id)
    if s is None:
        s = ReportSettings(workspace_id=ws.id)
        db.add(s)
    s.updated_by = user.id
    return s


@router.post("/w/{slug}/settings/report-branding")
async def branding_save(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    back = f"/w/{slug}/settings#report-branding"
    if p := billing.feature_problem(db, ws, report_branding.FEATURE, getattr(request.state, "plan_state", None)):
        return _redirect(back, p)
    form = await request.form()
    upload = form.get("logo")
    data = await upload.read(report_branding.LOGO_MAX + 1) if hasattr(upload, "read") else b""
    try:
        color = report_branding.check_color(str(form.get("color", "")))
        footer = report_branding.check_footer(str(form.get("footer", "")))
        kind = report_branding.check_logo(data) if data else None
    except report_branding.BrandError as e:
        return _redirect(back, str(e))
    s = _row(db, ws, user)
    s.brand_color, s.footer = color, footer
    if kind:
        s.logo, s.logo_type = data, kind
    elif form.get("remove_logo") == "on":
        s.logo = s.logo_type = None
    audit.record(db, "report_settings.changed", request=request, actor=user, workspace_id=ws.id, what="branding",
                 logo="new" if kind else ("removed" if form.get("remove_logo") == "on" else None))
    db.commit()
    return _redirect(back, "Report branding saved. New PDFs, Markdown downloads and shared pages use it.")


@router.post("/w/{slug}/settings/report-approval")
async def approval_save(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    back = f"/w/{slug}/settings#report-approval"
    form = await request.form()
    on = form.get("on") == "on"
    if on and (p := billing.feature_problem(db, ws, report_review.FEATURE, getattr(request.state, "plan_state", None))):
        return _redirect(back, p)
    members = set(db.scalars(select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == ws.id)))
    picked = set()
    for raw in form.getlist("reviewer"):
        try:
            uid = uuid.UUID(str(raw))
        except ValueError:
            continue
        if uid in members:
            picked.add(uid)
    if on and not picked:
        return _redirect(back, "Name at least one reviewer before turning approval on.")
    s = _row(db, ws, user)
    s.approval_on = on
    db.execute(delete(ReportReviewer).where(ReportReviewer.workspace_id == ws.id))
    db.add_all(ReportReviewer(workspace_id=ws.id, user_id=u) for u in picked)
    audit.record(db, "report_settings.changed", request=request, actor=user, workspace_id=ws.id, what="approval",
                 approval="on" if on else "off", reviewers=len(picked))
    db.commit()
    return _redirect(back, "Approval is on. Reports need a reviewer's approval before they're published or shared."
                     if on else "Approval is off. Editors can publish and share reports without it.")


def _reviewable(request: Request, db: Session, project_id: uuid.UUID, report_id: uuid.UUID, user: User):
    p, ws = _project(request, db, project_id, "viewer")
    r = reports.get(db, p.id, report_id)
    if r is None:
        raise HTTPException(404, "report not found")
    if not report_review.is_reviewer(db, ws, user):
        raise HTTPException(403, "only the workspace's named reviewers approve reports")
    return p, ws, r


@router.post("/p/{project_id}/r/{report_id}/approve")
def report_approve(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                   db: Session = SessionDep):
    p, ws, r = _reviewable(request, db, project_id, report_id, user)
    if not report_review.required(db, ws, getattr(request.state, "plan_state", None)):
        return _redirect(f"/p/{p.id}/r/{r.id}", "Approval isn't turned on in this workspace.")
    if r.approved_at is None:
        report_review.approve(db, ws, p, r, user, request)
        db.commit()
    return _redirect(f"/p/{p.id}/r/{r.id}", "Approved. Editors can now publish and share this version.")


@router.post("/p/{project_id}/r/{report_id}/withdraw")
def report_withdraw(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                    db: Session = SessionDep):
    p, ws, r = _reviewable(request, db, project_id, report_id, user)
    if r.approved_at is not None:
        report_review.withdraw(db, ws, p, r, user, request)
        db.commit()
    return _redirect(f"/p/{p.id}/r/{r.id}", "Approval withdrawn. Its share links stop until it's approved again.")

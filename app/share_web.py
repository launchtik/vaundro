"""Pages for sharing a report outside the workspace (app/report_shares.py).

- ``/p/{id}/r/{rid}/share``: the report's links, for editors: make one (shown once), revoke one, see every view.
- ``/s/{token}``: the shared report itself, for anyone with the link (and its password, if it has one).
- ``/w/{slug}/settings/report-sharing``: an owner turns sharing on or off, and revokes any link in the workspace.

Revoking is always allowed, also in a read-only workspace: it only ever makes a report less exposed.
"""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, auth, report_branding, report_shares, reports
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import Project, Report, ReportShare, User
from app.web import WebUser, _project, _redirect, _render, _ws, templates

router = APIRouter(include_in_schema=False)

PUBLIC_HEADERS = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}


def _report(db: Session, p: Project, report_id: uuid.UUID) -> Report:
    r = reports.get(db, p.id, report_id)
    if r is None:
        raise HTTPException(404, "report not found")
    return r


def _base(p: Project, r: Report) -> str:
    return f"/p/{p.id}/r/{r.id}/share"


def _page(request: Request, db: Session, p, ws, r, *, new_link: str | None = None, status_code: int = 200,
          form: dict | None = None):
    st = getattr(request.state, "plan_state", None)
    if report_shares.sweep(db, ws, st):
        db.commit()
    return _render(request, "report_share.html", status_code=status_code, ws=ws, project=p, r=r,
                   links=report_shares.links_for(db, r.id), views=report_shares.views_for(db, r.id),
                   problem=report_shares.problem(db, ws, st), new_link=new_link, form=form or {},
                   expiry_days=report_shares.EXPIRY_DAYS, password_min=report_shares.PASSWORD_MIN)


def _editor(request: Request, db: Session, project_id: uuid.UUID) -> tuple[Project, object]:
    """Editors only, but also in a read-only workspace (for reading the log and revoking)."""
    p, ws = _project(request, db, project_id, "viewer")
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, "this needs the editor role in the workspace")
    return p, ws


@router.get("/p/{project_id}/r/{report_id}/share", response_class=HTMLResponse)
def share_page(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
               db: Session = SessionDep):
    p, ws = _editor(request, db, project_id)
    return _page(request, db, p, ws, _report(db, p, report_id))


@router.post("/p/{project_id}/r/{report_id}/share", response_class=HTMLResponse)
def share_create(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, label: str = Form(""),
                 password: str = Form(""), expires: str = Form(""), names: str = Form(""),
                 user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    days = int(expires) if expires.isascii() and expires.isdigit() else None  # "²" is a digit int() refuses
    try:
        share, raw = report_shares.create(db, ws, r, user, label=label, password=password, days=days,
                                          show_names=names == "on", st=getattr(request.state, "plan_state", None))
    except report_shares.ShareError as e:
        return _page(request, db, p, ws, r, status_code=400,
                     form={"error": str(e), "label": label, "expires": expires, "names": names == "on"})
    audit.record(db, "report.shared", request=request, actor=user, workspace_id=ws.id, target=audit.preview(r.title),
                 project=p.name, password=bool(password) or None, expires_days=days, names_shown=share.show_names or None)
    db.commit()
    base = get_settings().base_url or str(request.base_url)
    return _page(request, db, p, ws, r, new_link=base.rstrip("/") + f"/s/{raw}")


@router.post("/p/{project_id}/r/{report_id}/share/{share_id}/revoke")
def share_revoke(project_id: uuid.UUID, report_id: uuid.UUID, share_id: uuid.UUID, request: Request,
                 user: User = WebUser, db: Session = SessionDep):
    p, ws = _editor(request, db, project_id)
    r = _report(db, p, report_id)
    share = report_shares.get(db, r.id, share_id)
    if share is None:
        raise HTTPException(404, "link not found")
    if report_shares.revoke(db, share, user):
        audit.record(db, "report.share_revoked", request=request, actor=user, workspace_id=ws.id,
                     target=audit.preview(r.title), project=p.name, link=share.label or None)
        db.commit()
    return _redirect(_base(p, r), "Link revoked. Anyone who opens it now sees that the report is no longer shared.")


# --- the workspace switch (owners) ------------------------------------------------------------------------

def settings_context(request: Request, db: Session, ws) -> dict:
    st = getattr(request.state, "plan_state", None)
    if report_shares.sweep(db, ws, st):
        db.commit()
    rows = db.execute(select(ReportShare, Report.title, Project.id, Project.name)
                      .join(Report, Report.id == ReportShare.report_id).join(Project, Project.id == Report.project_id)
                      .where(ReportShare.workspace_id == ws.id, ReportShare.revoked_at.is_(None))
                      .order_by(ReportShare.created_at.desc()).limit(200)).all()
    return {"sharing_on": ws.report_sharing, "sharing_plan_ok": report_shares.plan_allows(db, ws, st),
            "sharing_links": [(s, title, pid, pname) for s, title, pid, pname in rows
                              if s.expires_at is None or s.expires_at > report_shares.now()]}


@router.post("/w/{slug}/settings/report-sharing")
def sharing_switch(slug: str, request: Request, on: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    back = f"/w/{slug}/settings#report-sharing"
    if on == "on":
        if not report_shares.plan_allows(db, ws, getattr(request.state, "plan_state", None)):
            return _redirect(back, report_shares.problem(db, ws, getattr(request.state, "plan_state", None)))
        report_shares.set_sharing(db, ws, True, user, request)
        db.commit()
        return _redirect(back, "Sharing is on. Editors can now make links to reports from each report's Share page.")
    n = report_shares.set_sharing(db, ws, False, user, request)
    db.commit()
    return _redirect(back, "Sharing is off." + (f" {n} working link{'s' if n != 1 else ''} stopped." if n else ""))


@router.post("/w/{slug}/settings/report-sharing/{share_id}/revoke")
def sharing_revoke(slug: str, share_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    share = db.get(ReportShare, share_id)
    if share is None or share.workspace_id != ws.id:
        raise HTTPException(404, "link not found")
    if report_shares.revoke(db, share, user):
        r = db.get(Report, share.report_id)
        audit.record(db, "report.share_revoked", request=request, actor=user, workspace_id=ws.id,
                     target=audit.preview(r.title if r else ""), link=share.label or None)
        db.commit()
    return _redirect(f"/w/{slug}/settings#report-sharing", "Link revoked.")


# --- the shared report ------------------------------------------------------------------------------------

def _public(request: Request, name: str, status_code: int = 200, **ctx):
    resp = templates.TemplateResponse(request, name, {"user": None, "msg": None, **ctx}, status_code=status_code)
    resp.headers.update(PUBLIC_HEADERS)
    return resp


def _gone(request: Request, why: str):
    return _public(request, "shared_gone.html", status_code=404, why=why)


def _aliases(rv: reports.ReportView) -> dict:
    """Participant N for each participant, in the order they appear; Interview N for each source."""
    from app import spread
    people: dict = {}
    for s in rv.sources:
        key = spread.participant_key(s.transcript_id, s.participant) if s.transcript_id else ("gone", s.participant)
        people.setdefault(key, f"Participant {len(people) + 1}")
    return people


def report_context(db: Session, ws, r: Report, show_names: bool) -> dict:
    """What shared_report.html needs to show ``r`` to someone outside the workspace (also client portals)."""
    from app import spread
    p = db.get(Project, r.project_id)
    rv = reports.view(db, p, r)
    aliases = _aliases(rv)

    def who(src) -> str | None:
        if src is None:
            return None
        if show_names:
            return src.participant
        key = spread.participant_key(src.transcript_id, src.participant) if src.transcript_id \
            else ("gone", src.participant)
        return aliases.get(key)

    def where(src) -> str:
        if src is None:
            return "Not linked to an interview"
        title = src.title if show_names else f"Interview {src.label}"
        day = f"{src.interview_date.day} {src.interview_date:%b %Y}" if src.interview_date else ""
        return ", ".join(x for x in (who(src), title, day) if x)

    return {"rv": rv, "r": r, "where": where, "who": who, "brand": report_branding.for_workspace(db, ws),
            "participants": rv.participants if show_names else []}


def _show(request: Request, db: Session, opened: report_shares.Opened):
    share = opened.share
    report_shares.record_view(db, share, auth.client_ip(request), request.headers.get("user-agent", ""))
    db.commit()
    return _public(request, "shared_report.html", share=share,
                   **report_context(db, opened.ws, opened.report, share.show_names))


@router.get("/s/{token}", response_class=HTMLResponse)
def shared(token: str, request: Request, db: Session = SessionDep):
    opened = report_shares.open_link(db, token)
    if opened.report is None:
        return _gone(request, opened.stopped)
    share = opened.share
    if not report_shares.cookie_ok(share, request.cookies.get(report_shares.cookie_name(share))):
        return _public(request, "shared_password.html", token=token, error=None,
                       locked=report_shares.locked(share))
    return _show(request, db, opened)


@router.post("/s/{token}", response_class=HTMLResponse)
def shared_password(token: str, request: Request, password: str = Form(""), db: Session = SessionDep):
    opened = report_shares.open_link(db, token)
    if opened.report is None:
        return _gone(request, opened.stopped)
    share = opened.share
    if report_shares.locked(share):
        return _public(request, "shared_password.html", status_code=429, token=token, error=None, locked=True)
    ok = report_shares.check_password(db, share, password)
    db.commit()
    if not ok:
        return _public(request, "shared_password.html", status_code=403, token=token, locked=report_shares.locked(share),
                       error="That password isn't right.")
    resp = _redirect(f"/s/{token}")
    resp.set_cookie(report_shares.cookie_name(share), report_shares.cookie_value(share),
                    max_age=report_shares.COOKIE_HOURS * 3600, path=f"/s/{token}", httponly=True, samesite="lax",
                    secure=request.url.scheme == "https")
    resp.headers.update(PUBLIC_HEADERS)
    return resp

"""Pages for client portals (app/portals.py).

Owners (``/w/{slug}/portals``): make a portal, invite and remove people, publish and take back reports, read the
view log, close the portal. Taking things back is allowed in a read-only workspace too.

Clients (``/portal``): sign in with an emailed link, read the published reports, comment on them. These routes
read only the ``vaundro_portal`` cookie; no workspace route reads it.
"""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, auth, comments, mail, portals
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import Portal, Report, User
from app.share_web import _public, report_context
from app.web import WebUser, _redirect, _render, _ws
from app.web_auth import link_ip_throttle, link_throttle

router = APIRouter(include_in_schema=False)


# --- owners -----------------------------------------------------------------------------------------------

def _owner(request: Request, db: Session, slug: str):
    """Owners only, also in a read-only workspace (for taking things back)."""
    ws = _ws(request, db, slug, "viewer")
    if not auth.has_role(request.state.role, "owner"):
        raise HTTPException(403, "this needs the owner role in the workspace")
    return ws


def _portal(request: Request, db: Session, slug: str, portal_id: uuid.UUID):
    ws = _owner(request, db, slug)
    p = portals.get(db, ws, portal_id)
    if p is None:
        raise HTTPException(404, "portal not found")
    return ws, p


def _st(request: Request):
    return getattr(request.state, "plan_state", None)


@router.get("/w/{slug}/portals", response_class=HTMLResponse)
def portals_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _owner(request, db, slug)
    return _render(request, "portals.html", ws=ws, portals=portals.for_workspace(db, ws),
                   problem=portals.problem(db, ws, _st(request)))


@router.post("/w/{slug}/portals")
def portal_create(slug: str, request: Request, name: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    ws = _owner(request, db, slug)
    if p := portals.problem(db, ws, _st(request)):
        return _redirect(f"/w/{slug}/portals", p)
    try:
        portal = portals.create(db, ws, name, user)
    except portals.PortalError as e:
        return _redirect(f"/w/{slug}/portals", str(e))
    audit.record(db, "portal.created", request=request, actor=user, workspace_id=ws.id, target=portal.name)
    db.commit()
    return _redirect(f"/w/{slug}/portals/{portal.id}", "Portal made. Invite the client's people and publish reports.")


def _detail(request: Request, db: Session, ws, p: Portal, *, new_link: str | None = None, new_for: str = "",
            status_code: int = 200):
    return _render(request, "portal.html", status_code=status_code, ws=ws, portal=p, people=portals.people(db, p),
                   items=portals.items(db, p), views=portals.views(db, p),
                   reports=portals.reports_to_publish(db, ws), problem=portals.problem(db, ws, _st(request)),
                   new_link=new_link, new_for=new_for, mail_on=mail.enabled())


def _link(request: Request, raw: str) -> str:
    return (get_settings().base_url or str(request.base_url)).rstrip("/") + f"/portal/signin/{raw}"


@router.get("/w/{slug}/portals/{portal_id}", response_class=HTMLResponse)
def portal_page(slug: str, portal_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    return _detail(request, db, ws, p)


@router.post("/w/{slug}/portals/{portal_id}/people", response_class=HTMLResponse)
def person_invite(slug: str, portal_id: uuid.UUID, request: Request, email: str = Form(""), name: str = Form(""),
                  user: User = WebUser, db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    here = f"/w/{slug}/portals/{p.id}"
    if prob := portals.problem(db, ws, _st(request)):
        return _redirect(here, prob)
    try:
        person, raw = portals.invite(db, p, email, name, user)
    except portals.PortalError as e:
        return _redirect(here, str(e))
    audit.record(db, "portal.person_invited", request=request, actor=user, workspace_id=ws.id, target=person.email,
                 portal=p.name)
    db.commit()
    return _detail(request, db, ws, p, new_link=_link(request, raw), new_for=person.email)


@router.post("/w/{slug}/portals/{portal_id}/people/{person_id}/link", response_class=HTMLResponse)
def person_link(slug: str, portal_id: uuid.UUID, person_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    person = portals.person(db, p, person_id)
    if person is None:
        raise HTTPException(404, "person not found")
    if prob := portals.problem(db, ws, _st(request)):
        return _redirect(f"/w/{slug}/portals/{p.id}", prob)
    try:
        raw = portals.resend(db, p, person, user)
    except portals.PortalError as e:
        return _redirect(f"/w/{slug}/portals/{p.id}", str(e))
    audit.record(db, "portal.link_sent", request=request, actor=user, workspace_id=ws.id, target=person.email,
                 portal=p.name)
    db.commit()
    return _detail(request, db, ws, p, new_link=_link(request, raw), new_for=person.email)


@router.post("/w/{slug}/portals/{portal_id}/people/{person_id}/remove")
def person_remove(slug: str, portal_id: uuid.UUID, person_id: uuid.UUID, request: Request, user: User = WebUser,
                  db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    person = portals.person(db, p, person_id)
    if person is None:
        raise HTTPException(404, "person not found")
    if portals.remove_person(db, person):
        audit.record(db, "portal.person_removed", request=request, actor=user, workspace_id=ws.id,
                     target=person.email, portal=p.name)
        db.commit()
    return _redirect(f"/w/{slug}/portals/{p.id}", f"{person.email} can't open the portal any more.")


@router.post("/w/{slug}/portals/{portal_id}/items")
def item_publish(slug: str, portal_id: uuid.UUID, request: Request, report_id: str = Form(""), user: User = WebUser,
                 db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    here = f"/w/{slug}/portals/{p.id}"
    if prob := portals.problem(db, ws, _st(request)):
        return _redirect(here, prob)
    try:
        r = db.get(Report, uuid.UUID(report_id))
    except ValueError:
        r = None
    if r is None:
        return _redirect(here, "Pick a report.")
    try:
        portals.publish(db, ws, p, r, user, _st(request))
    except portals.PortalError as e:
        return _redirect(here, str(e))
    audit.record(db, "portal.report_published", request=request, actor=user, workspace_id=ws.id,
                 target=audit.preview(r.title), portal=p.name)
    db.commit()
    return _redirect(here, f"Published. People in {p.name} can read it now.")


@router.post("/w/{slug}/portals/{portal_id}/items/{item_id}/remove")
def item_remove(slug: str, portal_id: uuid.UUID, item_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    it = portals.item(db, p, item_id)
    if it is None:
        raise HTTPException(404, "item not found")
    if portals.unpublish(db, it):
        r = db.get(Report, it.report_id)
        audit.record(db, "portal.report_removed", request=request, actor=user, workspace_id=ws.id,
                     target=audit.preview(r.title if r else ""), portal=p.name)
        db.commit()
    return _redirect(f"/w/{slug}/portals/{p.id}", "Taken out of the portal. Its people can't open it any more.")


@router.post("/w/{slug}/portals/{portal_id}/close")
def portal_close(slug: str, portal_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws, p = _portal(request, db, slug, portal_id)
    if portals.revoke(db, p, user):
        audit.record(db, "portal.closed", request=request, actor=user, workspace_id=ws.id, target=p.name)
        db.commit()
    return _redirect(f"/w/{slug}/portals/{p.id}", "Portal closed. Nobody can sign in to it any more.")


# --- clients ----------------------------------------------------------------------------------------------

SENT = ("If that address is invited to a portal, a sign-in link is on its way. It works once and for "
        f"{portals.LINK_MINUTES} minutes.")


def _login(request: Request, status_code: int = 200, **ctx):
    return _public(request, "portal_login.html", status_code=status_code, mail_on=mail.enabled(), **ctx)


def _visitor(request: Request, db: Session):
    return portals.visitor(db, request.cookies.get(portals.COOKIE))


@router.get("/portal/login", response_class=HTMLResponse)
def login_page(request: Request):
    return _login(request)


@router.post("/portal/login", response_class=HTMLResponse)
def login_send(request: Request, email: str = Form(""), db: Session = SessionDep):
    email_n, ip = auth.normalize_email(email), auth.client_ip(request)
    if not mail.enabled():
        return _login(request, status_code=400)
    if not auth.valid_email(email_n):
        return _login(request, status_code=400, error="Enter a valid email address.", email=email)
    if link_throttle.blocked(f"p:{email_n}") or link_ip_throttle.blocked(f"ip:{ip}"):
        return _login(request, status_code=429, error="Too many requests. Wait 15 minutes and try again.")
    link_throttle.fail(f"p:{email_n}")
    link_ip_throttle.fail(f"ip:{ip}")
    portals.request_link(db, email_n)
    db.commit()
    return _login(request, sent=SENT)


@router.get("/portal/signin/{token}", response_class=HTMLResponse)
def signin_page(token: str, request: Request, db: Session = SessionDep):
    """A button, not an automatic sign-in, so a mail scanner that opens the link doesn't use it up."""
    person = portals.link_person(db, token)
    if person is None:
        return _login(request, status_code=404, error="That sign-in link has expired or was already used. "
                                                      "Ask for a new one below.")
    return _login(request, confirm=token, email=person.email)


@router.post("/portal/signin/{token}")
def signin(token: str, request: Request, db: Session = SessionDep):
    person = portals.link_person(db, token)
    if person is None:
        return _login(request, status_code=404, error="That sign-in link has expired or was already used. "
                                                      "Ask for a new one below.")
    raw = portals.sign_in(db, person)
    db.commit()
    resp = _redirect("/portal")
    resp.set_cookie(portals.COOKIE, raw, max_age=portals.SESSION_HOURS * 3600, path="/portal", httponly=True,
                    samesite="lax", secure=request.url.scheme == "https")
    return resp


@router.post("/portal/logout")
def logout(request: Request, db: Session = SessionDep):
    portals.sign_out(db, request.cookies.get(portals.COOKIE))
    db.commit()
    resp = _redirect("/portal/login")
    resp.delete_cookie(portals.COOKIE, path="/portal")
    return resp


def _closed(request: Request):
    """No working portal session: the sign-in page, as a 401 (never a page of the portal)."""
    return _login(request, status_code=401)


@router.get("/portal", response_class=HTMLResponse)
def home(request: Request, db: Session = SessionDep):
    v = _visitor(request, db)
    if v is None:
        return _closed(request)
    return _public(request, "portal_home.html", v=v, items=portals.readable(db, v))


def _item_page(request: Request, db: Session, v, row, *, error: str | None = None, body: str = "",
               status_code: int = 200):
    return _public(request, "shared_report.html", status_code=status_code, portal=v, item=row.item,
                   portal_comments=portals.thread(db, v, row), comment_error=error, comment_body=body,
                   **report_context(db, v.ws, row.report, False))


@router.get("/portal/r/{item_id}", response_class=HTMLResponse)
def item_page(item_id: uuid.UUID, request: Request, db: Session = SessionDep):
    v = _visitor(request, db)
    if v is None:
        return _closed(request)
    row = portals.open_item(db, v, item_id)
    if row is None:
        return _public(request, "shared_gone.html", status_code=404,
                       why="This report isn't in your portal any more, or is being updated.")
    portals.record_view(db, v, row)
    db.commit()
    return _item_page(request, db, v, row)


@router.post("/portal/r/{item_id}/comments", response_class=HTMLResponse)
def item_comment(item_id: uuid.UUID, request: Request, body: str = Form(""), db: Session = SessionDep):
    v = _visitor(request, db)
    if v is None:
        return _closed(request)
    row = portals.open_item(db, v, item_id)
    if row is None:
        return _public(request, "shared_gone.html", status_code=404,
                       why="This report isn't in your portal any more, or is being updated.")
    try:
        c = portals.comment(db, v, row, body)
    except comments.CommentError as e:
        return _item_page(request, db, v, row, error=str(e), body=body, status_code=400)
    db.commit()
    return _redirect(f"/portal/r/{item_id}#c-{c.id}")

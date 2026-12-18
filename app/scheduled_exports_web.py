"""Scheduled exports page, /w/{slug}/exports (app/scheduled_exports.py). Owners only: an export holds every
project, private ones included."""
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from app import billing, scheduled_exports
from app.api.deps import SessionDep
from app.models import User
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)


@router.get("/w/{slug}/exports", response_class=HTMLResponse)
def exports_page(slug: str, request: Request, user: User = WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "owner")
    st = getattr(request.state, "plan_state", None)
    return _render(request, "exports.html", ws=ws, s=scheduled_exports.schedule(db, ws),
                   files=scheduled_exports.files(db, ws), every=scheduled_exports.EVERY,
                   allowed=billing.allows(db, ws, scheduled_exports.FEATURE, st),
                   email_me=scheduled_exports.wants_email(db, ws, user), keep=scheduled_exports.KEEP)


@router.post("/w/{slug}/exports/schedule")
def exports_save(slug: str, request: Request, every: str = Form("off"), email_me: str = Form(""),
                 user: User = WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "owner")
    back = f"/w/{ws.slug}/exports"
    if every == "off":
        had = scheduled_exports.schedule(db, ws) is not None
        scheduled_exports.set_schedule(db, ws, None, user, request)
        scheduled_exports.set_email(db, ws, user, False)
        db.commit()
        return _redirect(back, "Scheduled exports are off, and the kept exports were deleted." if had else "Saved.")
    if every not in scheduled_exports.EVERY:
        raise HTTPException(422, "choose week, month or off")
    billing.require(db, ws, scheduled_exports.FEATURE, getattr(request.state, "plan_state", None))
    scheduled_exports.set_schedule(db, ws, every, user, request)
    scheduled_exports.set_email(db, ws, user, bool(email_me))
    db.commit()
    s = scheduled_exports.schedule(db, ws)
    when = s.next_run_at.strftime("%-d %b %Y, %H:%M UTC")
    return _redirect(back, f"Saved. The next export is made around {when}.")


@router.get("/w/{slug}/exports/{export_id}")
def exports_download(slug: str, export_id: uuid.UUID, request: Request, user: User = WebUser, db=SessionDep):
    ws = _ws(request, db, slug, "owner")
    f = scheduled_exports.get_file(db, ws, export_id)
    if f is None:
        raise HTTPException(404, "export not found")
    return scheduled_exports.download(db, request, ws, user, f)

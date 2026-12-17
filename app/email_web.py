"""Pages for email notifications (app/notify_email.py) and the weekly digest (app/digest.py).

- /account/email: which emails you get (mentions, replies, decision notes you own, digests, each workspace's digest).
- /email/stop/<token>: the "stop these emails" link in every optional email. Works without signing in; GET asks,
  POST turns it off. Mail apps post to it straight from their own unsubscribe button (RFC 8058), with no Origin
  header, so main.same_origin_writes lets posts here through: all a post can do is turn one person's email off,
  and only with that person's signed link.
- /w/<slug>/email-settings (owners): the digest (on, who, how often, which day) and whether emails may show quotes.
- /w/<slug>/digest/preview (owners): email yourself the digest as it would go out now.
"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app import audit, billing, digest, mail, notify_email
from app.api.deps import SessionDep
from app.models import DigestOptout, NotificationPrefs, User
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)

STOP_PREFIX = "/email/stop/"


# --- your own email settings -----------------------------------------------------------------------------

@router.get("/account/email", response_class=HTMLResponse)
def email_settings(request: Request, user: User = WebUser, db: Session = SessionDep):
    p = db.get(NotificationPrefs, user.id)
    on = {kind: notify_email.wants(db, user.id, kind) for kind in notify_email.KINDS}
    return _render(request, "account_email.html", on=on, saved=p is not None, mail_on=mail.enabled(),
                   digests=notify_email.visible_digest_workspaces(db, user))


@router.post("/account/email")
async def email_settings_save(request: Request, user: User = WebUser, db: Session = SessionDep):
    form = await request.form()
    p = notify_email.prefs(db, user.id)
    for kind, col in notify_email.COLUMN.items():
        setattr(p, col, form.get(kind) == "on")
    for ws, wanted in notify_email.visible_digest_workspaces(db, user):
        keep = form.get(f"ws-{ws.id}") == "on"
        if keep and not wanted:
            db.execute(delete(DigestOptout).where(DigestOptout.user_id == user.id,
                                                  DigestOptout.workspace_id == ws.id))
        elif wanted and not keep:
            db.add(DigestOptout(user_id=user.id, workspace_id=ws.id))
    db.commit()
    return _redirect("/account/email", "Saved.")


# --- the link in every optional email ---------------------------------------------------------------------

@router.get(STOP_PREFIX + "{token}", response_class=HTMLResponse)
def stop_page(token: str, request: Request, db: Session = SessionDep):
    found = notify_email.check_token(db, token)
    if found is None:
        return _render(request, "email_stop.html", valid=False, user=None, status_code=404)
    who, what = found
    return _render(request, "email_stop.html", valid=True, done=False, token=token, account=who.email,
                   what=notify_email.describe(db, what), user=None)


@router.post(STOP_PREFIX + "{token}", response_class=HTMLResponse)
async def stop(token: str, request: Request, db: Session = SessionDep):
    found = notify_email.check_token(db, token)
    one_click = (await request.form()).get("List-Unsubscribe") == "One-Click"
    if found is None:
        if one_click:
            return PlainTextResponse("This link doesn't work.", status_code=404)
        return _render(request, "email_stop.html", valid=False, user=None, status_code=404)
    who, what = found
    notify_email.stop(db, who, what)
    db.commit()
    if one_click:
        return PlainTextResponse("Done. You won't get these emails any more.")
    return _render(request, "email_stop.html", valid=True, done=True, account=who.email,
                   what=notify_email.describe(db, what), user=None)


# --- a workspace's email settings (owners) ----------------------------------------------------------------

def _int(value, allowed, default):
    try:
        n = int(str(value))
    except ValueError:
        return default
    return n if n in allowed else default


@router.post("/w/{slug}/email-settings")
async def workspace_email(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    form = await request.form()
    s = notify_email.workspace_settings(db, ws.id, create=True)
    before = (s.digest_enabled, s.digest_audience, s.digest_every_days, s.digest_weekday, s.email_quotes)
    enable = form.get("digest_enabled") == "on"
    if enable and not s.digest_enabled:
        billing.require(db, ws, digest.FEATURE, getattr(request.state, "plan_state", None))
    s.digest_enabled = enable
    audience = str(form.get("digest_audience", s.digest_audience))
    s.digest_audience = audience if audience in digest.AUDIENCES else s.digest_audience
    s.digest_every_days = _int(form.get("digest_every_days"), digest.EVERY, s.digest_every_days)
    s.digest_weekday = _int(form.get("digest_weekday"), range(7), s.digest_weekday)
    s.email_quotes = form.get("email_quotes") == "on"
    after = (s.digest_enabled, s.digest_audience, s.digest_every_days, s.digest_weekday, s.email_quotes)
    if after == before:
        return _redirect(f"/w/{slug}/settings#email", "Nothing changed.")
    s.updated_by = user.id
    audit.record(db, "workspace.email_settings", request=request, actor=user, workspace_id=ws.id, target=ws.name,
                 digest="on" if s.digest_enabled else "off", audience=s.digest_audience,
                 every_days=s.digest_every_days, weekday=digest.WEEKDAYS[s.digest_weekday],
                 quotes_in_email="yes" if s.email_quotes else "no")
    db.commit()
    return _redirect(f"/w/{slug}/settings#email", "Saved.")


@router.post("/w/{slug}/digest/preview")
def digest_preview(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    billing.require(db, ws, digest.FEATURE, getattr(request.state, "plan_state", None))
    if not mail.enabled():
        return _redirect(f"/w/{slug}/settings#email", "This server doesn't send email yet, so there's no preview.")
    s = notify_email.workspace_settings(db, ws.id)
    if not digest.preview(db, ws, user, "owner"):
        days = "7 days" if s.digest_every_days == 7 else "14 days"
        return _redirect(f"/w/{slug}/settings#email",
                         f"Nothing is new in the last {days}, so there's no digest to send yet.")
    db.commit()
    return _redirect(f"/w/{slug}/settings#email", f"Sent a preview to {user.email}.")


def workspace_context(db: Session, ws) -> dict:
    """What the workspace settings page needs for its Email section."""
    s = notify_email.workspace_settings(db, ws.id)
    return {"email": s, "mail_on": mail.enabled(), "next_digest": digest.next_send(s),
            "weekdays": digest.WEEKDAYS, "audiences": digest.AUDIENCES, "every": digest.EVERY,
            "send_hour": digest.SEND_HOUR}

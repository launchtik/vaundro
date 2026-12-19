"""Email about inbox lines (mentions, replies, being made a decision note's owner, and the lines workspace automations
add: an urgent tag, a published report, a review task), and each person's email settings.

When app/comments.py adds a line to someone's inbox, ``on_notification`` emails them too, if:
- this server sends email (app/mail.py: off without SMTP or Resend, without BASE_URL, and in the demo),
- the person confirmed their address (open sign-up) and hasn't turned that kind of email off,
- they weren't emailed about the same discussion in the last 15 minutes (the inbox still gets every line).
The email goes once the comment is saved (mail.queue), never if it rolls back.

What an email may show is the workspace owners' choice (``email_quotes``, off by default). Off, an email names
the project and workspace, who did what, and the report or decision note by its title, and links to Vaundro:
no comment text, no highlight quotes and no interview names (those can name participants). On, it adds the
comment's words, the highlight's quote and the interview's name.

Every email ends with a link to the person's email settings and a "stop these emails" link that works without
signing in. That link carries the person's id, what it stops, and an HMAC made with a random key kept for that
person only (``notification_prefs.email_key``), so it can only ever turn that one kind of email off for them.
The same link is in the List-Unsubscribe header (with List-Unsubscribe-Post, RFC 8058), so mail apps show their own
unsubscribe button. Turning email off never touches the inbox.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete as sa_delete, and_, select, text
from sqlalchemy.orm import Session

from app import mail
from app.config import get_settings
from app.models import (Comment, Decision, DigestOptout, Notification, NotificationPrefs, Project, User, Workspace,
                        WorkspaceEmailSettings)

KINDS = ("mention", "reply", "assigned", "automation", "digest")
COLUMN = {"mention": "email_mention", "reply": "email_reply", "assigned": "email_assigned",
          "automation": "email_automation", "digest": "email_digest"}
# Inbox kinds from automations (app/automations.py) share one email setting.
PREF = {"urgent": "automation", "published": "automation", "review": "automation"}
# "Stop emails about mentions", "Stop emails about replies", ...
STOP_WORDS = {"mention": "emails when someone mentions you", "reply": "emails when someone replies to you",
              "assigned": "emails when you're made the owner of a decision note",
              "automation": "emails from workspace automations (urgent tags, published reports, review tasks)",
              "digest": "weekly digests from every workspace", "all": "all notification emails"}
WHY = {"mention": "someone mentioned you in a comment",
       "reply": "someone replied in a discussion you wrote in",
       "assigned": "someone made you the owner of a decision note",
       "urgent": "a workspace owner set up an automation for a tag marked urgent",
       "published": "a workspace owner set up an automation for published reports",
       "review": "a workspace owner set up an automation that asks you to review interviews",
       "client": "a client commented in a portal you made, published to or own"}
QUIET = timedelta(minutes=15)   # at most one email per discussion per person in this time
QUOTE_MAX = 500


def now() -> datetime:
    return datetime.now(timezone.utc)


def _short(text: str, most: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


# --- settings ----------------------------------------------------------------------------------------

def prefs(db: Session, user_id: uuid.UUID) -> NotificationPrefs:
    """The person's email settings, made (all on) the first time they're needed."""
    p = db.get(NotificationPrefs, user_id)
    if p is None:
        p = NotificationPrefs(user_id=user_id, email_mention=True, email_reply=True, email_assigned=True,
                              email_automation=True, email_digest=True, email_key=secrets.token_hex(32))
        db.add(p)
        db.flush()
    return p


def wants(db: Session, user_id: uuid.UUID, kind: str) -> bool:
    p = db.get(NotificationPrefs, user_id)
    return True if p is None else bool(getattr(p, COLUMN[PREF.get(kind, kind)]))


def wants_digest(db: Session, user_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
    return wants(db, user_id, "digest") and db.get(DigestOptout, (user_id, workspace_id)) is None


def workspace_settings(db: Session, workspace_id: uuid.UUID, *, create: bool = False) -> WorkspaceEmailSettings:
    """What the workspace's owners chose. Unsaved defaults (digest off, no quotes) unless ``create``."""
    s = db.get(WorkspaceEmailSettings, workspace_id)
    if s is None:
        s = WorkspaceEmailSettings(workspace_id=workspace_id, digest_enabled=False, digest_audience="everyone",
                                   digest_every_days=7, digest_weekday=0, email_quotes=False)
        if create:
            db.add(s)
            db.flush()
    return s


def quotes_allowed(db: Session, workspace_id: uuid.UUID) -> bool:
    s = db.get(WorkspaceEmailSettings, workspace_id)
    return bool(s and s.email_quotes)


# --- "stop these emails" links ------------------------------------------------------------------------

def _sign(key: str, user_id: uuid.UUID, what: str) -> str:
    return hmac.new(key.encode(), f"{user_id}|{what}".encode(), hashlib.sha256).hexdigest()[:32]


def stop_token(db: Session, user_id: uuid.UUID, what: str) -> str:
    """``what`` is a kind (mention, reply, assigned, digest), "all", "digest-<workspace id hex>",
    "export-<workspace id hex>" or "report-<report id hex>"."""
    p = prefs(db, user_id)
    return f"{user_id.hex}.{what}.{_sign(p.email_key, user_id, what)}"


def check_token(db: Session, raw: str) -> tuple[User, str] | None:
    """The person and what the link stops, or None if it isn't a real link."""
    parts = (raw or "").split(".")
    if len(parts) != 3 or len(raw) > 200:
        return None
    uid_hex, what, sig = parts
    try:
        uid = uuid.UUID(hex=uid_hex)
    except ValueError:
        return None
    if not (what in KINDS or what == "all" or _workspace_of(what) or _export_of(what) or _report_of(what)):
        return None
    p = db.get(NotificationPrefs, uid)
    user = db.get(User, uid)
    if p is None or user is None or not hmac.compare_digest(_sign(p.email_key, uid, what), sig):
        return None
    return user, what


def _workspace_of(what: str) -> uuid.UUID | None:
    if not what.startswith("digest-"):
        return None
    try:
        return uuid.UUID(hex=what.removeprefix("digest-"))
    except ValueError:
        return None


def _export_of(what: str) -> uuid.UUID | None:
    """"export-<workspace id hex>": the emails saying a scheduled export of that workspace is ready."""
    if not what.startswith("export-"):
        return None
    try:
        return uuid.UUID(hex=what.removeprefix("export-"))
    except ValueError:
        return None


def _report_of(what: str) -> uuid.UUID | None:
    """"report-<report id hex>": a scheduled report's emails (app/integrations/report_schedule.py)."""
    if not what.startswith("report-"):
        return None
    try:
        return uuid.UUID(hex=what.removeprefix("report-"))
    except ValueError:
        return None


def describe(db: Session, what: str) -> str:
    """'emails when someone mentions you', 'the digest of Acme research', ..."""
    if (rid := _report_of(what)) is not None:
        from app.models import Report
        r = db.get(Report, rid)
        return f"the scheduled emails of the report {r.title}" if r else "this report's scheduled emails"
    if (ws_id := _export_of(what)) is not None:
        ws = db.get(Workspace, ws_id)
        return f"emails when an export of {ws.name} is ready" if ws else "emails when this workspace's export is ready"
    if (ws_id := _workspace_of(what)) is not None:
        ws = db.get(Workspace, ws_id)
        return f"the digest of {ws.name}" if ws else "this workspace's digest"
    return STOP_WORDS[what]


def stop(db: Session, user: User, what: str) -> None:
    """Turn off what a stop link names. The caller commits."""
    p = prefs(db, user.id)
    if what == "all":
        for col in COLUMN.values():
            setattr(p, col, False)
        from app.models import ExportEmail
        db.execute(sa_delete(ExportEmail).where(ExportEmail.user_id == user.id))
        db.execute(text("UPDATE report_schedules SET stopped_by = array_append(stopped_by, :u) "
                        "WHERE NOT (:u = ANY(stopped_by))"), {"u": user.id})
    elif (ws_id := _workspace_of(what)) is not None:
        if db.get(Workspace, ws_id) is not None and db.get(DigestOptout, (user.id, ws_id)) is None:
            db.add(DigestOptout(user_id=user.id, workspace_id=ws_id))
    elif (rid := _report_of(what)) is not None:
        from app.integrations import report_schedule
        report_schedule.stop(db, user, rid)
    elif (ws_id := _export_of(what)) is not None:
        from app.models import ExportEmail
        if (row := db.get(ExportEmail, (user.id, ws_id))) is not None:
            db.delete(row)
    else:
        setattr(p, COLUMN[what], False)


def footer(db: Session, user_id: uuid.UUID, what: str, why: str) -> tuple[str, dict[str, str]]:
    """The end of every optional email, and its List-Unsubscribe headers."""
    stop_url = mail.link(f"/email/stop/{stop_token(db, user_id, what)}")
    text = f"""
--
You're getting this because {why}.
Your email settings: {mail.link("/account/email")}
Stop {describe(db, what)}: {stop_url}
"""
    return text, {"List-Unsubscribe": f"<{stop_url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


# --- email for an inbox line -------------------------------------------------------------------------

def _recently_emailed(db: Session, user_id: uuid.UUID, c: Comment) -> bool:
    """Did this person get an email about the same discussion (same highlight, interview, report or note) lately?"""
    from app.comments import TARGETS
    for _, col in TARGETS.values():
        if (tid := getattr(c, col)) is not None:
            break
    else:
        return False
    return db.scalar(select(Notification.id).join(Comment, Comment.id == Notification.comment_id).where(
        Notification.user_id == user_id, Notification.emailed_at > now() - QUIET,
        getattr(Comment, col) == tid).limit(1)) is not None


def _thing(t, quotes: bool) -> str:
    """What the comment is on, as an email may name it."""
    if quotes or t.kind in ("report", "decision"):
        return t.label
    return "a highlight" if t.kind == "highlight" else "an interview"


def on_notification(db: Session, n: Notification) -> bool:
    """Email the person about the inbox line ``n`` (already flushed) when they want it. Returns True if queued."""
    if not mail.enabled():
        return False
    user = db.get(User, n.user_id)
    pref = "reply" if n.kind == "client" else n.kind  # client comments (app/portals.py) go with replies
    if user is None or user.email_confirmed_at is None or not wants(db, user.id, pref):
        return False
    project = db.get(Project, n.project_id)
    ws = db.get(Workspace, project.workspace_id)
    from app import workspace_rules
    if workspace_rules.closed_to(ws, user):
        return False  # closed to them until they turn on two-factor sign-in; the inbox line waits for them
    if n.kind in PREF:
        return _automation_email(db, n, user, project, ws)
    actor = db.get(User, n.actor_id) if n.actor_id else None
    who = actor.display_name if actor else "Someone"
    quotes = quotes_allowed(db, ws.id)
    where = f"{project.name} ({ws.name})"
    app_name = get_settings().app_name
    words = ""
    if n.comment_id is not None:
        from app import comments
        c = db.get(Comment, n.comment_id)
        if _recently_emailed(db, user.id, c):
            return False
        thing = _thing(comments.target_of(db, c), quotes)
        if n.kind == "mention":
            subject, what = f"{who} mentioned you in {project.name}", f"{who} mentioned you in a comment on {thing}"
        elif n.kind == "client":
            who = c.author_name or "A client"
            subject, what = f"{who} commented in {project.name}", f"{who} commented in a client portal on {thing}"
        else:
            subject, what = f"{who} replied in {project.name}", f"{who} replied in a discussion on {thing}"
        if quotes and c.body:
            words = f"\n“{_short(c.body, QUOTE_MAX)}”\n"
    else:
        d = db.get(Decision, n.decision_id)
        subject = f"{who} made you the owner of a decision note in {project.name}"
        what = f"{who} made you the owner of the decision note “{_short(d.title, 80)}”"
    end, headers = footer(db, user.id, pref, WHY[n.kind])
    body = f"""Hi {user.name or ''},

{what}, in {where}.
{words}
Open it in {app_name}:
{mail.link(f"/inbox/{n.id}")}
{end}""".replace("Hi ,", "Hi,")
    n.emailed_at = now()
    mail.queue(db, user.email, subject, body, headers)
    return True


def _automation_email(db: Session, n: Notification, user: User, project: Project, ws: Workspace) -> bool:
    """Email for an inbox line an automation made (app/automations.py). At most one email of a kind per person and
    project in QUIET, so a big import tagged urgent sends one email, not fifty (the inbox still gets every line).
    Names the project, the tag or the report; quotes only when the owners allowed them."""
    if db.scalar(select(Notification.id).where(Notification.user_id == user.id, Notification.kind == n.kind,
                                               Notification.project_id == project.id, Notification.id != n.id,
                                               Notification.emailed_at > now() - QUIET).limit(1)) is not None:
        return False
    from app.models import Highlight, Report, Tag
    where = f"{project.name} ({ws.name})"
    words = ""
    if n.kind == "urgent":
        tag = db.get(Tag, n.tag_id)
        subject = f"A highlight was tagged {tag.name} in {project.name}"
        what = f"A highlight was tagged {tag.name}"
        h = db.get(Highlight, n.highlight_id)
        if quotes_allowed(db, ws.id) and h is not None and h.text:
            words = f"\n“{_short(h.text, QUOTE_MAX)}”\n"
    elif n.kind == "published":
        r = db.get(Report, n.report_id)
        actor = db.get(User, n.actor_id) if n.actor_id else None
        subject = f"Report published in {project.name}: {_short(r.title, 80)}"
        what = f"{actor.display_name if actor else 'Someone'} marked the report “{_short(r.title, 80)}” published"
    else:
        tag = db.get(Tag, n.tag_id)
        count = len(n.transcript_ids or [])
        subject = f"{tag.name} now comes up in {count} interviews in {project.name}"
        what = (f"The tag {tag.name} now comes up in {count} interviews. Time to review them together and see "
                "whether it's a theme")
    end, headers = footer(db, user.id, "automation", WHY[n.kind])
    body = f"""Hi {user.name or ''},

{what}, in {where}.
{words}
Open it in {get_settings().app_name}:
{mail.link(f"/inbox/{n.id}")}
{end}""".replace("Hi ,", "Hi,")
    n.emailed_at = now()
    mail.queue(db, user.email, subject, body, headers)
    return True


def visible_digest_workspaces(db: Session, user: User) -> list[tuple[Workspace, bool]]:
    """Workspaces of ``user`` whose digest is on and that would send it to them: (workspace, still wanted)."""
    from app.digest import in_audience
    from app.models import WorkspaceMember
    rows = db.execute(select(Workspace, WorkspaceMember.role, WorkspaceEmailSettings)
                      .join(WorkspaceMember, and_(WorkspaceMember.workspace_id == Workspace.id,
                                                  WorkspaceMember.user_id == user.id))
                      .join(WorkspaceEmailSettings, WorkspaceEmailSettings.workspace_id == Workspace.id)
                      .where(WorkspaceEmailSettings.digest_enabled.is_(True))
                      .order_by(Workspace.created_at)).all()
    return [(ws, db.get(DigestOptout, (user.id, ws.id)) is None) for ws, role, s in rows
            if in_audience(role, s.digest_audience)]

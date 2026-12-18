"""Support requests (master plan step 37a, docs/support.md).

A signed-in customer opens a request from /support, optionally about one of their workspaces. The operator (an
account in OPERATOR_EMAILS) answers on /ops/support. A request is:

- ``open``: we owe a reply. ``reply_due_at`` is when, set from SUPPORT_REPLY_HOURS (or the shorter
  SUPPORT_PRIORITY_REPLY_HOURS for a workspace on a plan with priority support) when the customer writes, and
  kept at the earliest deadline while they add more before we answer.
- ``waiting``: we answered and wait on the customer. No deadline.
- ``resolved``: done. Either side can close it; the customer writing again opens it again.

The reply reminder (step 31) works from ``overdue`` and ``due_within`` and marks what it sent with
``mark_reminded``, so one deadline gets one reminder; a new deadline clears the mark.

Only what people type goes in: no interview, transcript, highlight or AI text is ever pulled in. Emails say that
something happened and link to the request; they don't carry the words, so a request never sits in an inbox.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import auth, help as help_topics, mail
from app.config import get_settings
from app.models import SupportMessage, SupportTemplate, SupportTicket, User, Workspace

STATUSES = ("open", "waiting", "resolved")
STATUS_LABELS = {"open": "Waiting for us", "waiting": "Waiting for you", "resolved": "Resolved"}
OPERATOR_STATUS_LABELS = {"open": "Open", "waiting": "Waiting on customer", "resolved": "Resolved"}
MAX_SUBJECT = 200
MAX_BODY = 20000
# Per account, per 24 hours: enough for anyone with a real problem, too few to flood the operator's inbox.
DAILY_TICKETS = 10
DAILY_MESSAGES = 60
PRIORITY_PLANS = {"business"}


class SupportError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def now() -> datetime:
    return auth.now()


# --- deadlines --------------------------------------------------------------------------------------------

def is_priority(db: Session, ws: Workspace | None) -> bool:
    """Priority support comes with the workspace's plan (Business). Self-hosted servers have no plans."""
    if ws is None:
        return False
    from app import billing
    if not billing.enabled():
        return False
    st = billing.state(db, ws)
    return bool(st.plan and st.plan.key in PRIORITY_PLANS)


def reply_hours(priority: bool) -> int:
    s = get_settings()
    return s.support_priority_reply_hours if priority else s.support_reply_hours


def _owe_reply(t: SupportTicket, at: datetime) -> None:
    """The customer wrote: we owe a reply. An earlier deadline still standing is kept."""
    due = at + timedelta(hours=reply_hours(t.priority))
    if t.status == "open" and t.reply_due_at is not None and t.reply_due_at <= due:
        return
    t.status, t.reply_due_at, t.reminded_at, t.resolved_at = "open", due, None, None


def overdue(db: Session, at: datetime | None = None) -> list[SupportTicket]:
    """Open requests past their reply deadline, oldest deadline first (for the reminder and /ops)."""
    at = at or now()
    return list(db.scalars(select(SupportTicket).where(
        SupportTicket.status == "open", SupportTicket.reply_due_at <= at).order_by(SupportTicket.reply_due_at)))


def due_within(db: Session, hours: float, at: datetime | None = None) -> list[SupportTicket]:
    """Open requests whose deadline falls in the next ``hours`` (not yet late), soonest first."""
    at = at or now()
    return list(db.scalars(select(SupportTicket).where(
        SupportTicket.status == "open", SupportTicket.reply_due_at > at,
        SupportTicket.reply_due_at <= at + timedelta(hours=hours)).order_by(SupportTicket.reply_due_at)))


def mark_reminded(db: Session, ticket: SupportTicket, at: datetime | None = None) -> bool:
    """Claim the reminder for this ticket's current deadline. False if another run already sent it."""
    res = db.execute(update(SupportTicket).where(
        SupportTicket.id == ticket.id, SupportTicket.reminded_at.is_(None), SupportTicket.status == "open")
        .values(reminded_at=at or now()))
    return res.rowcount == 1


# --- customer side ----------------------------------------------------------------------------------------

def _clean(subject: str, body: str) -> tuple[str, str]:
    subject = " ".join((subject or "").split())
    body = (body or "").replace("\r\n", "\n").strip()
    if not subject:
        raise SupportError("Write a short subject, so we know what it's about.")
    if len(subject) > MAX_SUBJECT:
        raise SupportError(f"Keep the subject under {MAX_SUBJECT} characters.")
    if not body:
        raise SupportError("Write what happened.")
    if len(body) > MAX_BODY:
        raise SupportError(f"Keep the message under {MAX_BODY:,} characters.")
    return subject, body


def _check_body(body: str) -> str:
    body = (body or "").replace("\r\n", "\n").strip()
    if not body:
        raise SupportError("Write a reply first.")
    if len(body) > MAX_BODY:
        raise SupportError(f"Keep the message under {MAX_BODY:,} characters.")
    return body


def _sent_today(db: Session, user: User) -> tuple[int, int]:
    since = now() - timedelta(hours=24)
    tickets = db.scalar(select(func.count()).select_from(SupportTicket).where(
        SupportTicket.user_id == user.id, SupportTicket.created_at > since)) or 0
    messages = db.scalar(select(func.count()).select_from(SupportMessage).join(
        SupportTicket, SupportTicket.id == SupportMessage.ticket_id).where(
        SupportTicket.user_id == user.id, SupportMessage.author == "customer",
        SupportMessage.created_at > since)) or 0
    return tickets, messages


def open_ticket(db: Session, user: User, category: str, subject: str, body: str,
                workspace: Workspace | None = None) -> SupportTicket:
    if category not in help_topics.CATEGORY_LABELS:
        raise SupportError("Choose what it's about.")
    subject, body = _clean(subject, body)
    tickets, messages = _sent_today(db, user)
    if tickets >= DAILY_TICKETS or messages >= DAILY_MESSAGES:
        raise SupportError("You've sent a lot of requests today. Add to one you already opened, or try again "
                           "tomorrow.")
    at = now()
    t = SupportTicket(user_id=user.id, workspace_id=workspace.id if workspace else None, category=category,
                      subject=subject, status="open", priority=is_priority(db, workspace),
                      last_customer_at=at, created_at=at, updated_at=at)
    _owe_reply(t, at)
    db.add(t)
    db.flush()
    db.add(SupportMessage(ticket_id=t.id, author="customer", body=body, created_at=at))
    _tell_operators(db, t, user, new=True)
    return t


def customer_reply(db: Session, user: User, t: SupportTicket, body: str) -> None:
    body = _check_body(body)
    if _sent_today(db, user)[1] >= DAILY_MESSAGES:
        raise SupportError("You've sent a lot of messages today. Try again tomorrow.")
    at = now()
    db.add(SupportMessage(ticket_id=t.id, author="customer", body=body, created_at=at))
    _owe_reply(t, at)
    t.last_customer_at = t.updated_at = at
    _tell_operators(db, t, user, new=False)


def customer_resolve(db: Session, t: SupportTicket) -> None:
    at = now()
    t.status, t.reply_due_at, t.resolved_at, t.updated_at = "resolved", None, at, at


def for_user(db: Session, user: User) -> list[SupportTicket]:
    return list(db.scalars(select(SupportTicket).where(SupportTicket.user_id == user.id)
                           .order_by(SupportTicket.updated_at.desc())))


def get_for_user(db: Session, user: User, number: int) -> SupportTicket | None:
    """The user's own request with this number, or None (someone else's looks the same as a missing one)."""
    return db.scalar(select(SupportTicket).where(SupportTicket.number == number, SupportTicket.user_id == user.id))


def waiting_count(db: Session, user: User) -> int:
    """Requests where we answered and the customer hasn't yet: shown as a count beside Support in the sidebar."""
    return db.scalar(select(func.count()).select_from(SupportTicket).where(
        SupportTicket.user_id == user.id, SupportTicket.status == "waiting")) or 0


def messages(db: Session, t: SupportTicket) -> list[SupportMessage]:
    return list(db.scalars(select(SupportMessage).where(SupportMessage.ticket_id == t.id)
                           .order_by(SupportMessage.created_at, SupportMessage.id)))


# --- operator side ----------------------------------------------------------------------------------------

def get(db: Session, number: int) -> SupportTicket | None:
    return db.scalar(select(SupportTicket).where(SupportTicket.number == number))


def operator_reply(db: Session, operator: User, t: SupportTicket, body: str, then: str) -> None:
    """``then``: "waiting" (wait on the customer), "resolved", or "open" (a holding reply: we still owe one,
    with a fresh deadline)."""
    if then not in STATUSES:
        raise SupportError("Choose what happens after the reply.")
    body = _check_body(body)
    at = now()
    db.add(SupportMessage(ticket_id=t.id, author="operator", author_email=operator.email, body=body, created_at=at))
    t.last_operator_at = t.updated_at = at
    set_status(t, then, at)
    customer = db.get(User, t.user_id)
    if customer is not None and mail.enabled():
        app = get_settings().app_name
        mail.queue(db, customer.email, f"Re: {t.subject} [#{t.number}]",
                   f"We replied to your {app} support request #{t.number}, \"{t.subject}\".\n\n"
                   f"Read it and answer here:\n{mail.link(f'/support/{t.number}')}\n\n"
                   + ("We've marked it resolved. Writing again opens it again.\n" if then == "resolved" else ""))


def set_status(t: SupportTicket, status: str, at: datetime | None = None) -> None:
    if status not in STATUSES:
        raise SupportError("Unknown status.")
    at = at or now()
    if status == "open":
        t.status, t.reply_due_at, t.reminded_at, t.resolved_at = "open", at + timedelta(hours=reply_hours(t.priority)), None, None
    elif status == "waiting":
        t.status, t.reply_due_at, t.resolved_at = "waiting", None, None
    else:
        t.status, t.reply_due_at, t.resolved_at = "resolved", None, at
    t.updated_at = at


@dataclass
class Row:
    ticket: SupportTicket
    email: str
    workspace: str | None
    late: bool


def queue(db: Session, status: str | None = "active", limit: int = 300) -> list[Row]:
    """Requests for /ops/support. ``active`` = open and waiting; open ones first by deadline."""
    q = (select(SupportTicket, User.email, Workspace.name)
         .join(User, User.id == SupportTicket.user_id)
         .outerjoin(Workspace, Workspace.id == SupportTicket.workspace_id))
    if status == "active":
        q = q.where(SupportTicket.status != "resolved")
    elif status in STATUSES:
        q = q.where(SupportTicket.status == status)
    q = q.order_by((SupportTicket.status != "open"), SupportTicket.reply_due_at.asc().nulls_last(),
                   SupportTicket.updated_at.desc()).limit(limit)
    at = now()
    return [Row(t, email, ws, t.status == "open" and t.reply_due_at is not None and t.reply_due_at <= at)
            for t, email, ws in db.execute(q).all()]


def counts(db: Session) -> dict[str, int]:
    rows = db.execute(select(SupportTicket.status, func.count()).group_by(SupportTicket.status)).all()
    out = {s: 0 for s in STATUSES}
    out.update({s: n for s, n in rows})
    out["late"] = db.scalar(select(func.count()).select_from(SupportTicket).where(
        SupportTicket.status == "open", SupportTicket.reply_due_at <= now())) or 0
    return out


def open_by_workspace(db: Session) -> dict[uuid.UUID, int]:
    """Requests not yet resolved, per workspace (the /ops customer list)."""
    return dict(db.execute(select(SupportTicket.workspace_id, func.count()).where(
        SupportTicket.status != "resolved", SupportTicket.workspace_id.is_not(None))
        .group_by(SupportTicket.workspace_id)).all())


def templates(db: Session) -> list[SupportTemplate]:
    return list(db.scalars(select(SupportTemplate).order_by(SupportTemplate.name)))


def save_template(db: Session, name: str, body: str, template_id: int | None = None) -> SupportTemplate:
    name = " ".join((name or "").split())
    body = (body or "").replace("\r\n", "\n").strip()
    if not name or len(name) > 100:
        raise SupportError("Give the template a name under 100 characters.")
    if not body or len(body) > MAX_BODY:
        raise SupportError("Write the template's text.")
    tpl = db.get(SupportTemplate, template_id) if template_id else None
    if template_id and tpl is None:
        raise SupportError("That template is gone. Reload the page.")
    if tpl is None:
        tpl = SupportTemplate(name=name, body=body)
        db.add(tpl)
    else:
        tpl.name, tpl.body, tpl.updated_at = name, body, now()
    db.flush()
    return tpl


def _tell_operators(db: Session, t: SupportTicket, customer: User, new: bool) -> None:
    """Email every operator: a new request, or a customer's reply. The subject and a link, never the words."""
    from app import ops
    if not mail.enabled():
        return
    app = get_settings().app_name
    what = "New support request" if new else "Customer replied to support request"
    due = t.reply_due_at.strftime("%Y-%m-%d %H:%M UTC") if t.reply_due_at else None
    body = (f"{what} #{t.number} on {app}: \"{t.subject}\"\n"
            f"About: {help_topics.CATEGORY_LABELS.get(t.category, t.category)}"
            + (" · priority support" if t.priority else "") + "\n"
            f"From: {customer.email}\n"
            + (f"Reply by: {due}\n" if due else "")
            + f"\nRead and answer it on the operator dashboard:\n{mail.link(f'/ops/support/{t.number}')}\n")
    for to in sorted(ops.operator_emails()):
        if to != customer.email.lower():
            mail.queue(db, to, f"[{app} support] #{t.number}: {t.subject}", body)

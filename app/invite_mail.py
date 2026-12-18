"""Invitation emails (master plan step 36): when an owner invites someone by address and ticks "Email the
invite", the invite link goes to that address. Someone who already has an account here is added straight away
and gets a short note saying so instead.

Off when email is off (app/mail.py). Links use BASE_URL, never the request's host. The owner always sees the link
too, so an email that doesn't arrive costs nothing. A workspace sends at most DAILY_LIMIT of these in 24 hours,
so a workspace can't be used to send mail to strangers in bulk; over that, the invite is still made and the owner
sends the link themselves.
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, auth, mail
from app.config import get_settings
from app.models import AuditEvent, User, Workspace, WorkspaceInvite

DAILY_LIMIT = 20
ACTIONS = ("invite.emailed", "member.added_emailed")
_ROLE = {"owner": "an owner", "editor": "an editor", "viewer": "a viewer"}
_CAN = {"owner": "Owners manage members and the workspace's settings, and can add and change research.",
        "editor": "Editors add and change research: interviews, highlights, tags and reports.",
        "viewer": "Viewers can read and search the research but not change it."}


def sent_recently(db: Session, ws_id) -> int:
    return db.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.workspace_id == ws_id, AuditEvent.action.in_(ACTIONS),
        AuditEvent.created_at > auth.now() - timedelta(hours=24))) or 0


def problem(db: Session, ws: Workspace) -> str | None:
    """Why no invite email can go now, or None."""
    if not mail.enabled():
        return "Email isn't set up on this server, so send the link yourself."
    if sent_recently(db, ws.id) >= DAILY_LIMIT:
        return (f"{ws.name} has sent {DAILY_LIMIT} invite emails in the last 24 hours, the most it can, "
                "so send this link yourself.")
    return None


def _who(u: User) -> str:
    return f"{u.name} ({u.email})" if u.name else u.email


def send_invite(db: Session, request: Request, ws: Workspace, inviter: User, inv: WorkspaceInvite, raw: str) -> None:
    """Queue the invite email (sent when ``db`` commits) and record it in the activity log."""
    app = get_settings().app_name
    body = f"""{_who(inviter)} invited you to the {ws.name} workspace on {app}, as {_ROLE[inv.role]}.

Open this link to join. It works once, until {inv.expires_at.strftime('%-d %B %Y')}:
{mail.link(f"/invite/{raw}")}

{_CAN[inv.role]}

If you weren't expecting this, you can ignore this email. Nothing happens unless you open the link.
"""
    mail.queue(db, inv.email, f"{inviter.display_name} invited you to {ws.name} on {app}", body)
    audit.record(db, "invite.emailed", request=request, actor=inviter, workspace_id=ws.id, target=inv.email,
                 role=inv.role)


def send_added(db: Session, request: Request, ws: Workspace, inviter: User, member: User, role: str) -> None:
    """Tell someone who already had an account that they were added to a workspace."""
    app = get_settings().app_name
    body = f"""{_who(inviter)} added you to the {ws.name} workspace on {app}, as {_ROLE[role]}.

Log in to open it:
{mail.link(f"/w/{ws.slug}")}

{_CAN[role]}
"""
    mail.queue(db, member.email, f"You're now in {ws.name} on {app}", body)
    audit.record(db, "member.added_emailed", request=request, actor=inviter, workspace_id=ws.id,
                 target=member.email, role=role)

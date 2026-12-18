"""Audit log streaming (master plan step 80): every new activity log entry goes to the owners' own security tools.

It is a webhook event, ``audit.event``: an owner ticks it for an address on the Webhooks page, and from then on each
``audit_events`` row of the workspace (and each sign-in or account entry of one of its members, as the workspace's
activity log shows them) is queued by ``audit.record`` in the same transaction and sent like any webhook: signed the
Standard Webhooks way, retried, never to a private address (app/webhooks.py). Business plan feature
``audit_streaming``; the other events stay on the ``webhooks`` feature. The payload is the log entry as owners see it
on /w/{slug}/audit: never a secret, since ``audit.record`` never holds one.
"""
from __future__ import annotations

from sqlalchemy import any_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditEvent, WebhookEndpoint, Workspace, WorkspaceMember

EVENT = "audit.event"
FEATURE = "audit_streaming"


def payload(ev: AuditEvent) -> dict:
    from app import audit, webhooks
    return {"entry": {"action": ev.action, "what": audit.label(ev.action), "at": webhooks.now().isoformat(),
                      "actor_id": str(ev.actor_id) if ev.actor_id else None, "actor_email": ev.actor_email,
                      "target": ev.target, "ip": ev.ip, "details": dict(ev.details or {}),
                      "workspace_entry": ev.workspace_id is not None}}


def queue(db: Session, ev: AuditEvent) -> None:
    """Queue ``ev`` for every address that streams the log of a workspace it belongs to. Called by audit.record."""
    if get_settings().demo_mode:
        return
    from app import audit, webhooks
    with db.no_autoflush:  # record() is called mid-change; don't write half-made rows to look up addresses
        if ev.workspace_id is not None:
            ids = select(Workspace.id).where(Workspace.id == ev.workspace_id)
        elif ev.actor_id is not None and ev.action in audit.MEMBER_ACCOUNT_ACTIONS:
            ids = select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == ev.actor_id)
        else:
            return
        streamed = db.scalars(select(Workspace).where(Workspace.id.in_(
            select(WebhookEndpoint.workspace_id).where(WebhookEndpoint.workspace_id.in_(ids),
                                                       WebhookEndpoint.enabled.is_(True),
                                                       EVENT == any_(WebhookEndpoint.events))))).all()
        for ws in streamed:
            webhooks.emit(db, ws, None, EVENT, lambda _quotes: payload(ev))

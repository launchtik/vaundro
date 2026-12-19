"""Transcript access log: who opened a transcript's full text, when, from where, and how.

Recorded when a transcript is opened on the web page, read through the JSON API or
the MCP server's ``get_transcript``, and for every transcript in a workspace export.
Search results and highlight lists (short excerpts) are not recorded. Rows live in
``transcript_views``, which the database keeps append-only for at least a year, like
the audit log. Owners read it at ``/w/{slug}/access`` and
``GET /api/v1/workspaces/{id}/access-log``.

``record_view`` only adds the row; the caller commits.
"""
import uuid

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Transcript, TranscriptView, User


# How a transcript can be opened, as stored in transcript_views.via, with words for the filter.
VIAS = {"web": "On the web page", "API": "API (signed in)", "API token": "API token", "MCP": "MCP server",
        "export": "Workspace export"}


def via_for(request: Request) -> str:
    if request.url.path.startswith("/api/"):
        return "API token" if request.headers.get("authorization") else "API"
    return "web"


def record_view(db: Session, t: Transcript, workspace_id: uuid.UUID, user: User | None, via: str,
                ip: str | None = None) -> TranscriptView:
    v = TranscriptView(workspace_id=workspace_id, project_id=t.project_id, transcript_id=t.id,
                       transcript_title=t.title, actor_id=user.id if user else None,
                       actor_email=user.email if user else None, via=via, ip=ip or None)
    # the public demo keeps no log: its rows can't be deleted for a year, so a visitor's titles would outlive their
    # copy (and a script could fill the disk)
    if not get_settings().demo_mode:
        db.add(v)
    return v


def record_request_view(db: Session, request: Request, t: Transcript, workspace_id: uuid.UUID) -> TranscriptView:
    ip = request.client.host if request.client else None
    return record_view(db, t, workspace_id, getattr(request.state, "user", None), via_for(request), ip)


def for_workspace(db: Session, workspace_id: uuid.UUID, limit: int = 100, before: int | None = None,
                  transcript_id: uuid.UUID | None = None, filt=None) -> list[TranscriptView]:
    """Newest first. ``filt`` is an app.log_tools.LogFilter (what = how it was opened: web, API, MCP...)."""
    q = select(TranscriptView).where(TranscriptView.workspace_id == workspace_id)
    if filt is not None:
        q = filt.apply(q, TranscriptView, TranscriptView.via)
    if transcript_id is not None:
        q = q.where(TranscriptView.transcript_id == transcript_id)
    if before is not None:
        q = q.where(TranscriptView.id < before)
    return list(db.scalars(q.order_by(TranscriptView.id.desc()).limit(limit)).all())

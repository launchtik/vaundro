"""Onboarding progress: how far each workspace has got through the first-run steps, and when.

The rows (``workspace_onboarding``, migration 0025) are written by database triggers whenever a
workspace gets its first project, transcript, highlight or answered AI question, so every way in
counts. Only the sample project button is noted here, from app/web.py. Times only: no names of
projects or people, no interview text. The rows stay in this database and go with the workspace.

Read them with ``vaundro onboarding`` (docs/analytics.md). The internal admin dashboard, when it
exists, reads them through ``rows()`` and ``funnel()``.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Workspace, WorkspaceOnboarding

# Column, and the step as people would say it, in the order of the getting-started guide.
STEPS = [
    ("first_project_at", "First project"),
    ("first_transcript_at", "First interview added"),
    ("first_highlight_at", "First highlight"),
    ("first_question_at", "First AI question answered"),
]


def note_sample(db: Session, workspace_id: uuid.UUID) -> None:
    """The sample project was opened in this workspace (the first time counts). In the caller's transaction."""
    stmt = insert(WorkspaceOnboarding).values(workspace_id=workspace_id, sample_opened_at=func.now())
    db.execute(stmt.on_conflict_do_update(
        index_elements=[WorkspaceOnboarding.workspace_id], set_={"sample_opened_at": stmt.excluded.sample_opened_at},
        where=WorkspaceOnboarding.sample_opened_at.is_(None)))


def step_reached(row: WorkspaceOnboarding | None) -> int:
    """How many of the four steps are done, counted in order (a later step without an earlier one still counts
    as reached: a team that imports highlights has a highlight without having added an interview by hand)."""
    if row is None:
        return 0
    return max((i + 1 for i, (col, _) in enumerate(STEPS) if getattr(row, col) is not None), default=0)


def rows(db: Session, since: datetime | None = None) -> list[tuple[Workspace, WorkspaceOnboarding | None]]:
    """Every workspace, newest first, with its progress (None if it has done nothing yet)."""
    q = (select(Workspace, WorkspaceOnboarding)
         .outerjoin(WorkspaceOnboarding, WorkspaceOnboarding.workspace_id == Workspace.id)
         .order_by(Workspace.created_at.desc()))
    if since is not None:
        q = q.where(Workspace.created_at >= since)
    return [(w, o) for w, o in db.execute(q).all()]


def funnel(db: Session, since: datetime | None = None) -> dict[str, int]:
    """How many workspaces reached each step (and opened the sample project), out of how many."""
    got = rows(db, since)
    out = {"workspaces": len(got)}
    for col, _ in STEPS + [("sample_opened_at", "")]:
        out[col] = sum(1 for _, o in got if o is not None and getattr(o, col) is not None)
    return out

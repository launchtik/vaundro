"""Approval before a report is published or shared (master plan step 77, plan feature "report_approval", Business).

Workspace owners turn approval on and name reviewers (``report_settings.approval_on``, ``report_reviewers``,
migration 0058). While it is on, a report needs one reviewer's approval before an editor can mark it published or
make a share link, and its share links only open while it is approved. Any later change to the report's text,
findings or quotes sends it back to review: the ``before_commit`` hook below clears the approval in the same
transaction as the change. Each step (approved, approval withdrawn, sent back to review) is a note in the report's
version history (app/versions.py) and an audit event.

Approving is set with plain SQL, like publishing, so it isn't itself a change to the text. A reviewer must still be
a member of the workspace who can see the project. Without the plan feature, approval isn't required (a lapsed plan
never stops a team publishing), but the settings are kept.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from sqlalchemy import event, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key
from sqlalchemy.orm.attributes import set_committed_value

from app import audit, billing, versions
from app.models import Project, Report, ReportReviewer, ReportSettings, User, Workspace, WorkspaceMember

FEATURE = "report_approval"
RESET_NOTE = "Sent back to review: changed after it was approved"


def required(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> bool:
    s = db.get(ReportSettings, ws.id)
    return bool(s and s.approval_on) and billing.allows(db, ws, FEATURE, st)


def reviewers(db: Session, ws_id: uuid.UUID) -> list[User]:
    """Named reviewers who are still members of the workspace."""
    return list(db.scalars(select(User).join(ReportReviewer, ReportReviewer.user_id == User.id)
                           .join(WorkspaceMember, (WorkspaceMember.user_id == User.id)
                                 & (WorkspaceMember.workspace_id == ws_id))
                           .where(ReportReviewer.workspace_id == ws_id).order_by(User.name, User.email)))


def is_reviewer(db: Session, ws: Workspace, user: User) -> bool:
    return any(u.id == user.id for u in reviewers(db, ws.id))


def blocked(db: Session, ws: Workspace, r: Report, st: billing.PlanState | None = None) -> str | None:
    """Why ``r`` can't be published or shared yet, or None."""
    if r.approved_at is None and required(db, ws, st):
        return "This report needs a reviewer's approval before it can be published or shared."
    return None


def content_hash(db: Session, report_id: uuid.UUID) -> str:
    snap = versions.snapshot(db, "report", report_id) or {}
    raw = json.dumps(versions.content("report", snap), default=str, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _set(db: Session, r: Report, at, by, digest) -> None:
    db.execute(update(Report).where(Report.id == r.id)
               .values(approved_at=at, approved_by=by, approved_hash=digest).execution_options(synchronize_session=False))
    for k, v in (("approved_at", at), ("approved_by", by), ("approved_hash", digest)):
        set_committed_value(r, k, v)  # so the session doesn't see a change to save as a version


def approve(db: Session, ws: Workspace, p: Project, r: Report, user: User, request=None) -> None:
    """A reviewer approves the report as it is now. The caller checks the reviewer and commits."""
    db.flush()
    from app import webhooks
    _set(db, r, webhooks.now(), user.id, content_hash(db, r.id))
    versions.record(db, "report", r.id, user.id, note=f"Approved by {user.name or user.email}")
    audit.record(db, "report.approved", request=request, actor=user, workspace_id=ws.id,
                 target=audit.preview(r.title), project=p.name)


def withdraw(db: Session, ws: Workspace, p: Project, r: Report, user: User, request=None) -> None:
    _set(db, r, None, None, None)
    versions.record(db, "report", r.id, user.id, note=f"Approval withdrawn by {user.name or user.email}")
    audit.record(db, "report.approval_withdrawn", request=request, actor=user, workspace_id=ws.id,
                 target=audit.preview(r.title), project=p.name)


# --- any change sends an approved report back to review ---------------------------------------------------

@event.listens_for(Session, "before_commit", insert=True)  # before app/versions.py records the new version
def _back_to_review(session: Session) -> None:
    if not session.info.get("versions_touched") and not session.new and not session.dirty and not session.deleted:
        return
    session.flush()
    ids = [i for kind, i in session.info.get("versions_touched") or () if kind == "report"]
    if not ids:
        return
    rows = session.execute(select(Report.id, Report.title, Report.approved_hash, Project.workspace_id, Project.name)
                           .join(Project, Project.id == Report.project_id)
                           .where(Report.id.in_(ids), Report.approved_at.is_not(None))).all()
    actor_id = session.info.get("actor_id")
    actor = session.get(User, actor_id) if actor_id else None
    for rid, title, digest, ws_id, pname in rows:
        if content_hash(session, rid) == digest:
            continue
        session.execute(update(Report).where(Report.id == rid).values(approved_at=None, approved_by=None,
                                                                      approved_hash=None)
                        .execution_options(synchronize_session=False))
        r = session.identity_map.get(identity_key(Report, rid))
        if r is not None:
            for k in ("approved_at", "approved_by", "approved_hash"):
                set_committed_value(r, k, None)
        session.info.setdefault("versions_notes", {})[("report", rid)] = RESET_NOTE
        audit.record(session, "report.review_reset", actor=actor, workspace_id=ws_id, target=audit.preview(title),
                     project=pname)

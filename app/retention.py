"""Retention rules (master plan step 75): owners set how long a workspace keeps its interviews.

- One rule per workspace (``retention_rules``): a period in months and an action. Interviews older than the period
  (by interview date, or the day they were added when they have none) are archived or deleted, with their
  highlights. No rule means nothing is archived or deleted by age. Owners only, at /w/{slug}/retention.
- Archive sets ``transcripts.archived_at``: the interview is read-only (see ``_read_only`` below) and left out of
  the project's interview list and search unless asked for. Turning the rule off brings every archived interview back.
- Delete warns first: each interview gets a ``retention_notices`` row and the owners one email, a week (NOTICE)
  before it goes. It then goes through ``recycle_bin.put()``, so it can be restored until the bin period ends.
- ``plan()`` decides what a run would do. The preview and the run both use it, so they always agree.
- A background thread checks every hour and runs each rule once a day, under a Postgres advisory lock, so two
  containers never run it together. Each run and each archived or deleted interview is in the audit log.
- Plan feature ``retention`` (Business on the hosted service; every self-hosted install). When the plan stops
  including it, the rule is kept but nothing runs, pending warnings are dropped, and nothing is deleted.
"""
from __future__ import annotations

import calendar
import logging
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import Date, cast, delete, event, func, inspect, select, text, update
from sqlalchemy.orm import Session, defer

from app import audit, billing, mail, recycle_bin, workspace_rules
from app.db import SessionLocal, engine
from app.models import (Highlight, Project, RetentionNotice, RetentionRule, Transcript, User, Workspace,
                        WorkspaceMember)

log = logging.getLogger(__name__)

FEATURE = "retention"
ACTIONS = {"archive": "Archive them", "delete": "Delete them"}
MAX_MONTHS = 120
NOTICE = timedelta(days=7)
INTERVAL_SECONDS = 3600
LOCK_KEY = 7_202_675


def now() -> datetime:
    return datetime.now(timezone.utc)


def months_before(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def age_of(t: Transcript) -> date:
    return t.interview_date or t.created_at.astimezone(timezone.utc).date()


def _age():
    """The date an interview's age is counted from."""
    return func.coalesce(Transcript.interview_date, cast(func.timezone("UTC", Transcript.created_at), Date))


# --- settings -------------------------------------------------------------------------------------------------

def rule(db: Session, ws: Workspace) -> RetentionRule | None:
    return db.get(RetentionRule, ws.id)


def set_rule(db: Session, ws: Workspace, months: int | None, action: str | None, user: User, request=None) -> None:
    """Set the rule, change it, or turn it off (months None). Turning it off brings archived interviews back.
    Any change drops pending delete warnings, so nothing is deleted without a fresh one. The caller commits."""
    r = rule(db, ws)
    db.execute(delete(RetentionNotice).where(RetentionNotice.workspace_id == ws.id))
    if months is None:  # also brings back interviews archived elsewhere and imported here
        if r is not None:
            db.delete(r)
        back = db.execute(update(Transcript).where(Transcript.archived_at.is_not(None), Transcript.project_id.in_(
            select(Project.id).where(Project.workspace_id == ws.id))).values(archived_at=None)).rowcount
        if r is not None or back:
            audit.record(db, "workspace.retention_off", request=request, actor=user, workspace_id=ws.id,
                         target=ws.name, unarchived=back)
        return
    if action not in ACTIONS or not 1 <= months <= MAX_MONTHS:
        raise ValueError("rule")
    if r is None:
        db.add(RetentionRule(workspace_id=ws.id, months=months, action=action, set_by=user.id))
    elif (r.months, r.action) == (months, action):
        return
    else:
        r.months, r.action, r.set_by, r.last_error = months, action, user.id, None
    audit.record(db, "workspace.retention_set", request=request, actor=user, workspace_id=ws.id, target=ws.name,
                 months=months, rule=action)


# --- what a run does ------------------------------------------------------------------------------------------

@dataclass
class Plan:
    now: list[Transcript] = field(default_factory=list)    # archived or deleted by this run
    warn: list[Transcript] = field(default_factory=list)   # delete only: warned by this run, deleted a week later
    waiting: list[tuple[Transcript, datetime]] = field(default_factory=list)  # warned earlier, and when they go


def _interviews(db: Session, ws: Workspace, older_than: date):
    return (select(Transcript).options(defer(Transcript.body), defer(Transcript.segments))
            .join(Project, Project.id == Transcript.project_id)
            .where(Project.workspace_id == ws.id, _age() < older_than)
            .order_by(_age(), Transcript.id))


def plan(db: Session, ws: Workspace, r: RetentionRule, at: datetime | None = None) -> Plan:
    at = at or now()
    cutoff = months_before(at.date(), r.months)
    if r.action == "archive":
        return Plan(now=list(db.scalars(_interviews(db, ws, cutoff).where(Transcript.archived_at.is_(None)))))
    out = Plan()
    warned = dict(db.execute(select(RetentionNotice.transcript_id, RetentionNotice.warned_at)
                             .where(RetentionNotice.workspace_id == ws.id)).all())
    for t in db.scalars(_interviews(db, ws, months_before((at + NOTICE).date(), r.months))):
        w = warned.get(t.id)
        if w is None:
            out.warn.append(t)
        elif w + NOTICE <= at and age_of(t) < cutoff:
            out.now.append(t)
        else:
            out.waiting.append((t, max(w + NOTICE, at)))
    return out


# --- running it -----------------------------------------------------------------------------------------------

def _owners(db: Session, ws: Workspace) -> list[User]:
    return list(db.scalars(select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == ws.id, WorkspaceMember.role == "owner")
                           .order_by(User.email)))


def _warn_owners(db: Session, ws: Workspace, n: int, on: datetime) -> None:
    """One email to each owner: how many interviews go and when, with a link. No titles, names or quotes."""
    if not mail.enabled():
        return
    when = on.strftime("%-d %B %Y")
    for u in _owners(db, ws):
        if u.email_confirmed_at is None or workspace_rules.closed_to(ws, u):
            continue
        body = (f"The retention rule of the workspace {ws.name} will delete {n} interview{'s' if n != 1 else ''}, "
                f"with their highlights, on or after {when}.\n\n"
                f"See which ones, or change the rule, here:\n{mail.link(f'/w/{ws.slug}/retention')}\n\n"
                "Deleted interviews go to the recycle bin first, where an owner can restore them until the bin "
                "period ends.\n\nYou get this email because you are an owner of the workspace.\n")
        mail.queue(db, u.email, f"{n} interview{'s' if n != 1 else ''} in {ws.name} will be deleted on {when}", body)


def run_workspace(db: Session, ws: Workspace, r: RetentionRule, at: datetime | None = None) -> Plan:
    """Carry out ``plan()`` for one workspace. The caller commits."""
    at = at or now()
    if not billing.allows(db, ws, FEATURE):
        db.execute(delete(RetentionNotice).where(RetentionNotice.workspace_id == ws.id))
        r.last_run_at, r.last_error = at, "The plan doesn't include retention rules, so nothing was archived or deleted."
        return Plan()
    p = plan(db, ws, r, at)
    if r.action == "archive" and p.now:
        db.execute(update(Transcript).where(Transcript.id.in_([t.id for t in p.now])).values(archived_at=at)
                   .execution_options(synchronize_session=False))
        for t in p.now:
            audit.record(db, "retention.archived", workspace_id=ws.id, target=t.title, transcript=str(t.id))
    elif r.action == "delete":
        for t in p.now:
            title, tid = t.title, str(t.id)
            recycle_bin.put(db, "transcript", t)
            audit.record(db, "retention.deleted", workspace_id=ws.id, target=title, transcript=tid)
        for t in p.warn:
            db.add(RetentionNotice(transcript_id=t.id, workspace_id=ws.id, warned_at=at))
        if p.warn:
            _warn_owners(db, ws, len(p.warn), at + NOTICE)
    r.last_run_at, r.last_error = at, None
    audit.record(db, "retention.run", workspace_id=ws.id, target=ws.name, rule=r.action, months=r.months,
                 done=len(p.now), warned=len(p.warn))
    return p


def run(at: datetime | None = None) -> int:
    """Run every rule not yet run today, each workspace in its own transaction. Returns how many ran."""
    at = at or now()
    today = datetime(at.year, at.month, at.day, tzinfo=timezone.utc)
    ran = 0
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}):
            return 0
        try:
            with SessionLocal() as db:
                due = list(db.scalars(select(RetentionRule.workspace_id).where(
                    (RetentionRule.last_run_at.is_(None)) | (RetentionRule.last_run_at < today))))
            for ws_id in due:
                with SessionLocal() as db:
                    db.info["no_automation"] = True  # removals are not new research
                    r, ws = db.get(RetentionRule, ws_id), db.get(Workspace, ws_id)
                    if r is None or ws is None:
                        continue
                    try:
                        run_workspace(db, ws, r, at)
                        db.commit()
                        ran += 1
                    except Exception:  # noqa: BLE001 - one workspace's failure must not stop the others
                        db.rollback()
                        log.exception("A retention run failed")
                        db.execute(update(RetentionRule).where(RetentionRule.workspace_id == ws_id).values(
                            last_run_at=at, last_error="The last run failed. It will be tried again tomorrow."))
                        db.commit()
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
    return ran


# --- archived interviews are read-only ------------------------------------------------------------------------

class Archived(HTTPException):
    def __init__(self) -> None:
        super().__init__(409, "This interview is archived by the workspace's retention rule, so it can't be changed. "
                              "An owner can turn the rule off to bring it back.")


@event.listens_for(Session, "before_flush")
def _read_only(session: Session, _ctx, _instances) -> None:
    """Refuse changes to an archived interview and its highlights. Deleting one, and the archive mark itself,
    stay allowed, and so do redaction and workspace import (they set session.info["archive_edit_ok"])."""
    if session.info.get("archive_edit_ok"):
        return
    t_ids = set()
    for o in list(session.new) + list(session.dirty):
        if isinstance(o, Transcript) and o not in session.new and o.archived_at is not None:
            changed = {a.key for a in inspect(o).attrs if a.history.has_changes()} - {"archived_at", "updated_at"}
            if changed:
                raise Archived()
        elif isinstance(o, Highlight) and o.transcript_id is not None:
            t_ids.add(o.transcript_id)
    if t_ids:
        with session.no_autoflush:
            if session.scalar(select(Transcript.id).where(Transcript.id.in_(t_ids),
                                                          Transcript.archived_at.is_not(None)).limit(1)):
                raise Archived()


# --- background check -----------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop(first_delay: float) -> None:
    wait = first_delay
    while not _stop.wait(wait):
        try:
            run()
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Retention check crashed")
        wait = INTERVAL_SECONDS


def start_background(first_delay: float = 300) -> bool:
    global _thread
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="retention", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()

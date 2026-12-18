"""Scheduled workspace exports (master plan step 67): the same zip as Settings > Export (app/export.py), made every
week or every month and kept on the server for the workspace's owners to download.

- Owners turn it on at /w/{slug}/exports and choose how often. It is the "scheduled_exports" plan feature (Team and
  Business on the hosted service, every self-hosted install). When the plan no longer has it, no new exports are
  made; the ones already made can still be downloaded until they are replaced or the schedule is turned off.
- Each export is built as the owner who set the schedule (or, if they are no longer an owner, the longest-standing
  owner), records every transcript in the transcript access log and the run in the audit log, like a download does.
  A workspace export holds every project, private ones included, which is why only owners can see or download them.
- The newest KEEP exports are kept; older ones are deleted when a new one is made. Turning the schedule off deletes
  them all.
- Owners who ask for it get an email when an export is ready. It holds a link to the exports page and nothing from
  the workspace: no names of projects or interviews, no quotes, never the file.
- A background thread checks once an hour. Each run claims a workspace by moving its next_run_at forward with one
  UPDATE, so two servers never make the same export.
"""
from __future__ import annotations

import calendar
import hashlib
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app import access_log, audit, billing, mail, notify_email, workspace_rules
from app.db import SessionLocal
from app.models import (ExportEmail, ExportSchedule, ScheduledExport, User, Workspace, WorkspaceMember)

log = logging.getLogger(__name__)

FEATURE = "scheduled_exports"
EVERY = {"week": "every week", "month": "every month"}
RUN_HOUR = 3              # UTC, a quiet hour for the server
KEEP = 4
INTERVAL_SECONDS = 3600
RETRY_AFTER = timedelta(hours=6)


def now() -> datetime:
    return datetime.now(timezone.utc)


def next_after(every: str, at: datetime) -> datetime:
    """The first RUN_HOUR after ``at``: a week later, or the same day next month (the month's last day if shorter)."""
    if every == "week":
        d = (at + timedelta(days=7)).date()
    else:
        y, m = (at.year + (at.month == 12), at.month % 12 + 1)
        d = at.date().replace(year=y, month=m, day=min(at.day, calendar.monthrange(y, m)[1]))
    return datetime(d.year, d.month, d.day, RUN_HOUR, tzinfo=timezone.utc)


def first_run(at: datetime) -> datetime:
    """The first export after turning the schedule on: the next RUN_HOUR, so owners don't wait a whole week."""
    t = datetime(at.year, at.month, at.day, RUN_HOUR, tzinfo=timezone.utc)
    return t if t > at else t + timedelta(days=1)


# --- settings -------------------------------------------------------------------------------------------------

def schedule(db: Session, ws: Workspace) -> ExportSchedule | None:
    return db.get(ExportSchedule, ws.id)


def set_schedule(db: Session, ws: Workspace, every: str | None, user: User, request=None) -> None:
    """Turn the schedule on (``every`` week|month), change it, or turn it off (None). The caller commits."""
    s = schedule(db, ws)
    if every is None:
        if s is None:
            return
        db.delete(s)
        n = db.execute(delete(ScheduledExport).where(ScheduledExport.workspace_id == ws.id)).rowcount
        audit.record(db, "workspace.export_schedule_off", request=request, actor=user, workspace_id=ws.id,
                     target=ws.name, deleted_exports=n)
        return
    if every not in EVERY:
        raise ValueError("every")
    at = now()
    if s is None:
        db.add(ExportSchedule(workspace_id=ws.id, every=every, next_run_at=first_run(at), set_by=user.id))
    elif s.every != every:
        last = s.last_run_at
        s.every, s.set_by = every, user.id
        s.next_run_at = next_after(every, last) if last else first_run(at)
        if s.next_run_at <= at:
            s.next_run_at = first_run(at)
    else:
        return
    audit.record(db, "workspace.export_scheduled", request=request, actor=user, workspace_id=ws.id, target=ws.name,
                 every=every)


def set_email(db: Session, ws: Workspace, user: User, on: bool) -> None:
    row = db.get(ExportEmail, (user.id, ws.id))
    if on and row is None:
        db.add(ExportEmail(user_id=user.id, workspace_id=ws.id))
    elif not on and row is not None:
        db.delete(row)


def wants_email(db: Session, ws: Workspace, user: User) -> bool:
    return db.get(ExportEmail, (user.id, ws.id)) is not None


def files(db: Session, ws: Workspace) -> list[ScheduledExport]:
    return list(db.scalars(select(ScheduledExport).where(ScheduledExport.workspace_id == ws.id)
                           .order_by(ScheduledExport.created_at.desc())))


def get_file(db: Session, ws: Workspace, export_id: uuid.UUID) -> ScheduledExport | None:
    f = db.get(ScheduledExport, export_id)
    return f if f is not None and f.workspace_id == ws.id else None


def download(db: Session, request, ws: Workspace, user: User, f: ScheduledExport):
    """The stored file as a download, recorded like a fresh export: the audit log, and every interview in it that
    still exists in the transcript access log."""
    from fastapi.responses import Response
    from app.models import Transcript
    ip = request.client.host if request.client else None
    for t in db.scalars(select(Transcript).where(Transcript.id.in_(f.transcript_ids or []))):
        access_log.record_view(db, t, ws.id, user, "scheduled export", ip)
    audit.record(db, "workspace.scheduled_export_downloaded", request=request, actor=user, workspace_id=ws.id,
                 target=ws.name, made_at=f.created_at.isoformat(), bytes=f.size_bytes)
    db.commit()
    return Response(f.data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{f.filename}"', "Cache-Control": "no-store"})


# --- making one -----------------------------------------------------------------------------------------------

def _owners(db: Session, ws: Workspace) -> list[User]:
    return list(db.scalars(select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == ws.id, WorkspaceMember.role == "owner")
                           .order_by(WorkspaceMember.created_at, User.email)))


def _builder(db: Session, ws: Workspace, s: ExportSchedule) -> User | None:
    owners = _owners(db, ws)
    return next((u for u in owners if u.id == s.set_by), owners[0] if owners else None)


def make(db: Session, ws: Workspace, s: ExportSchedule, at: datetime | None = None) -> ScheduledExport | None:
    """Build and keep one export now. The caller has claimed the run and commits."""
    from app import export
    at = at or now()
    who = _builder(db, ws, s)
    if who is None:
        s.last_error = "The workspace has no owner."
        return None
    data, transcripts = export.build_export(db, ws, who)
    for t in transcripts:
        access_log.record_view(db, t, ws.id, who, "scheduled export (made)")
    f = ScheduledExport(workspace_id=ws.id, filename=export.filename(ws), data=data, size_bytes=len(data),
                        sha256=hashlib.sha256(data).hexdigest(), transcripts=len(transcripts),
                        transcript_ids=[t.id for t in transcripts], created_at=at)
    db.add(f)
    db.flush()
    old = [x.id for x in files(db, ws)[KEEP:]]
    if old:
        db.execute(delete(ScheduledExport).where(ScheduledExport.id.in_(old)))
    s.last_run_at, s.last_error = at, None
    audit.record(db, "workspace.export_scheduled_run", actor_email=who.email, workspace_id=ws.id, target=ws.name,
                 transcripts=len(transcripts), bytes=len(data), every=s.every)
    _email(db, ws)
    return f


def _email(db: Session, ws: Workspace) -> int:
    """Tell the owners who asked that an export is ready: a link, nothing from the workspace."""
    sent = 0
    for u in _owners(db, ws):
        if not wants_email(db, ws, u) or u.email_confirmed_at is None or workspace_rules.closed_to(ws, u):
            continue
        end, headers = notify_email.footer(db, u.id, f"export-{ws.id.hex}",
                                           "you asked to hear when this workspace's scheduled export is ready")
        body = (f"A new export of the workspace {ws.name} is ready to download:\n"
                f"{mail.link(f'/w/{ws.slug}/exports')}\n\n"
                "You'll need to sign in. Only the workspace's owners can download it.\n" + end)
        mail.queue(db, u.email, f"Your scheduled export of {ws.name} is ready", body, headers)
        sent += 1
    return sent


def _claim(db: Session, s: ExportSchedule, at: datetime) -> bool:
    nxt = next_after(s.every, at)
    done = db.execute(update(ExportSchedule).where(ExportSchedule.workspace_id == s.workspace_id,
                                                   ExportSchedule.next_run_at == s.next_run_at)
                      .values(next_run_at=nxt).returning(ExportSchedule.workspace_id)).first()
    if done is not None:
        s.next_run_at = nxt
    return done is not None


def run(at: datetime | None = None) -> int:
    """Make every export that is due, each in its own transaction. Returns how many were made."""
    at = at or now()
    made = 0
    with SessionLocal() as db:
        due = list(db.scalars(select(ExportSchedule.workspace_id).where(ExportSchedule.next_run_at <= at)))
    for ws_id in due:
        with SessionLocal() as db:
            s = db.get(ExportSchedule, ws_id)
            ws = db.get(Workspace, ws_id)
            if s is None or ws is None or s.next_run_at > at:
                continue
            if not billing.allows(db, ws, FEATURE):
                # kept as it is, so it starts again if the plan comes back; looked at again tomorrow
                db.execute(update(ExportSchedule).where(ExportSchedule.workspace_id == ws_id)
                           .values(next_run_at=at + timedelta(days=1)))
                db.commit()
                continue
            if not _claim(db, s, at):
                db.rollback()
                continue
            db.commit()  # the claim holds even if building fails
            try:
                if make(db, ws, s, at) is not None:
                    made += 1
                db.commit()
            except Exception:  # noqa: BLE001 - one workspace's failure must not stop the others
                db.rollback()
                log.exception("A scheduled export failed")
                with SessionLocal() as db2:
                    db2.execute(update(ExportSchedule).where(ExportSchedule.workspace_id == ws_id)
                                .values(last_error="The export couldn't be made. It will be tried again.",
                                        next_run_at=func.least(ExportSchedule.next_run_at, at + RETRY_AFTER)))
                    db2.commit()
    return made


# --- background check -----------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop(first_delay: float) -> None:
    wait = first_delay
    while not _stop.wait(wait):
        try:
            run()
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Scheduled export check crashed")
        wait = INTERVAL_SECONDS


def start_background(first_delay: float = 240) -> bool:
    global _thread
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="scheduled-exports", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()

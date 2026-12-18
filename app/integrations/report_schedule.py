"""Scheduled reports (master plan step 71b): a report emailed weekly or monthly to workspace members.

An owner picks a report, how often (week or month) and who gets it (everyone who can see its project, or the
owners among them). The email holds the report's title and links to it, its PDF and its Markdown, never the report's
text, like scheduled exports. A private project's report goes only to the people who can see that project, and
nobody gets it while the workspace's sign-in rules close it to them. Each email ends with a stop link that takes that
person off this report's schedule (``report_schedules.stopped_by``).

A background thread checks once an hour; each run claims a schedule by moving next_run_at forward with one UPDATE,
so two servers never send the same email. Plan feature ``integrations``: off the plan, nothing is sent and the
schedule waits; owners can still remove it.
"""
from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import audit, billing, mail, notify_email, workspace_rules
from app.db import SessionLocal
from app.integrations import FEATURE
from app.models import Project, Report, ReportSchedule, User, Workspace
from app.scheduled_exports import EVERY, first_run, next_after, now

log = logging.getLogger(__name__)

AUDIENCE = {"everyone": "everyone who can see the project", "owners": "the workspace's owners"}
INTERVAL_SECONDS = 3600


def schedules(db: Session, ws: Workspace) -> list[tuple[ReportSchedule, Report, Project]]:
    return list(db.execute(select(ReportSchedule, Report, Project)
                           .join(Report, Report.id == ReportSchedule.report_id)
                           .join(Project, Project.id == Report.project_id)
                           .where(ReportSchedule.workspace_id == ws.id).order_by(Project.name, Report.title)))


def reports(db: Session, ws: Workspace) -> list[tuple[Report, Project]]:
    """Every report in the workspace, for an owner's picker (owners see private projects too)."""
    return list(db.execute(select(Report, Project).join(Project, Project.id == Report.project_id)
                           .where(Project.workspace_id == ws.id).order_by(Project.name, Report.title)))


def report_in(db: Session, ws: Workspace, report_id: uuid.UUID) -> tuple[Report, Project] | None:
    row = db.execute(select(Report, Project).join(Project, Project.id == Report.project_id)
                     .where(Report.id == report_id, Project.workspace_id == ws.id)).first()
    return tuple(row) if row else None


def set_schedule(db: Session, ws: Workspace, r: Report, every: str | None, audience: str, user: User,
                 request=None) -> None:
    """Turn a report's schedule on or change it (``every`` week|month), or off (None). The caller commits."""
    s = db.get(ReportSchedule, r.id)
    if every is None:
        if s is not None:
            db.delete(s)
            audit.record(db, "integration.report_schedule_off", request=request, actor=user, workspace_id=ws.id,
                         target=r.title)
        return
    if every not in EVERY or audience not in AUDIENCE:
        raise ValueError("every or audience")
    if s is None:
        db.add(ReportSchedule(report_id=r.id, workspace_id=ws.id, every=every, audience=audience,
                              next_run_at=first_run(now()), set_by=user.id))
    elif (s.every, s.audience) != (every, audience):
        if s.every != every:
            s.next_run_at = next_after(every, s.last_run_at) if s.last_run_at else first_run(now())
            if s.next_run_at <= now():
                s.next_run_at = first_run(now())
        s.every, s.audience, s.set_by = every, audience, user.id
    else:
        return
    audit.record(db, "integration.report_scheduled", request=request, actor=user, workspace_id=ws.id, target=r.title,
                 every=every, audience=audience)


def recipients(db: Session, ws: Workspace, p: Project, s: ReportSchedule) -> list[User]:
    from app import automations
    people = automations.recipients(db, p, s.audience, None)  # only ever people who can see the project
    return [u for u in people if u.email_confirmed_at is not None and u.id not in (s.stopped_by or [])
            and not workspace_rules.closed_to(ws, u)]


def send(db: Session, ws: Workspace, p: Project, r: Report, s: ReportSchedule) -> int:
    """Email the report's links to its recipients. The caller commits."""
    page = f"/p/{p.id}/r/{r.id}"
    n = 0
    for u in recipients(db, ws, p, s):
        end, headers = notify_email.footer(db, u.id, f"report-{r.id.hex}",
                                           f"an owner of {ws.name} scheduled this report {EVERY[s.every]}")
        body = (f"The report \"{r.title}\" in {ws.name}, as it stands today:\n{mail.link(page)}\n\n"
                f"PDF: {mail.link(page + '/pdf')}\nMarkdown: {mail.link(page + '/md')}\n\n"
                "You'll need to sign in.\n" + end)
        mail.queue(db, u.email, f"Report: {r.title}", body, headers)
        n += 1
    s.last_run_at, s.last_error = now(), None
    audit.record(db, "integration.report_sent", workspace_id=ws.id, target=r.title, recipients=n)
    return n


def stop(db: Session, user: User, report_id: uuid.UUID) -> None:
    """The email's stop link: this person gets no more emails for that report. The caller commits."""
    s = db.get(ReportSchedule, report_id)
    if s is not None and user.id not in (s.stopped_by or []):
        s.stopped_by = [*(s.stopped_by or []), user.id]


def run(at: datetime | None = None) -> int:
    """Send every schedule that is due, each in its own transaction. Returns how many reports were sent."""
    at = at or now()
    sent = 0
    with SessionLocal() as db:
        due = list(db.scalars(select(ReportSchedule.report_id).where(ReportSchedule.next_run_at <= at)))
    for rid in due:
        with SessionLocal() as db:
            s = db.get(ReportSchedule, rid)
            if s is None or s.next_run_at > at:
                continue
            ws, r = db.get(Workspace, s.workspace_id), db.get(Report, rid)
            p = db.get(Project, r.project_id)
            if not billing.allows(db, ws, FEATURE):
                s.next_run_at = at + timedelta(days=1)  # kept, so it starts again if the plan comes back
                db.commit()
                continue
            claimed = db.execute(update(ReportSchedule).where(ReportSchedule.report_id == rid,
                                                              ReportSchedule.next_run_at == s.next_run_at)
                                 .values(next_run_at=next_after(s.every, at)).returning(ReportSchedule.report_id)).first()
            if claimed is None:
                db.rollback()
                continue
            try:
                send(db, ws, p, r, s)
                db.commit()
                sent += 1
            except Exception:  # noqa: BLE001 - one schedule's failure must not stop the others
                db.rollback()
                log.exception("A scheduled report failed")
    return sent


_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop(first_delay: float) -> None:
    wait = first_delay
    while not _stop.wait(wait):
        try:
            run()
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Scheduled report check crashed")
        wait = INTERVAL_SECONDS


def start_background(first_delay: float = 300) -> bool:
    global _thread
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="scheduled-reports", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()

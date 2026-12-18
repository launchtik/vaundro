"""Predefined automations (master plan step 70): ready-made switches a workspace's owners turn on instead of wiring
webhooks themselves.

The automations
    summary on upload            every new interview gets an AI summary (app/ai/analysis.summarize)
    suggest after transcription  a recording transcribed on the server gets AI tag suggestions (app/ai/tag_suggest.py)
    urgent tag                   when a highlight gets the tag the owners chose, the people they chose hear about it
    review task                  when a tag appears in N interviews of a project (5 by default), the chosen person
                                 gets an inbox task with links to those interviews (once per project and tag)
    report published             when a report is marked published, the people the owners chose hear about it
    Friday digest                the existing research digest (app/digest.py); this page only links to its settings

How they run: the same session hooks as webhooks and tagging rules (app/webhooks.py). ``on_commit`` reads the
events webhooks collected in the change (new interviews, tags put on highlights) and, in the same transaction,
queues AI work and adds inbox lines. Nothing runs when ``session.info["no_automation"]`` is set (whole-workspace
imports, the background threads themselves) or in the demo. Report publishing is a plain-SQL update, so its route
calls ``report_published``.

AI: the two AI automations run only when switched on AND the workspace has its own AI settings (its own key or its
own AI server). They never use the server-wide key. Their work is queued with the change and run by a background
thread in the app (``start_background``, AUTOMATIONS_BACKGROUND); tests call ``run_due``.

Notifications are inbox lines (``notifications`` kinds urgent, published, review) and, by app/notify_email.py's
rules, emails. Only people who can see the project ever get one, so a private project's highlights and reports
never reach anyone outside it. The person whose own action set it off isn't told about it.

Plans: the "automations" feature (Team and Business; every self-hosted install). Without it nothing fires and
switches can only be turned off. Owners only; every change is in the activity log.
"""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, inspect, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (AutomationRun, AutomationSettings, AutomationThemeReview, Highlight, HighlightTag,
                        Notification, Project, Report, Tag, TagSuggestionRun, Transcript, User, Workspace,
                        WorkspaceAISettings, WorkspaceMember)

log = logging.getLogger("vaundro.automations")

FEATURE = "automations"
AUDIENCES = {"owners": "Workspace owners", "everyone": "Everyone who can see the project",
             "person": "One person"}
SWITCHES = {  # column -> name, for the page and the activity log
    "summary_on_upload": "Summary on upload",
    "suggest_after_transcription": "Suggested tags after transcription",
    "urgent_on": "Notify on an urgent tag",
    "review_on": "Review task when interviews share a theme",
    "published_on": "Notice when a report is published",
}
AI_SWITCHES = ("summary_on_upload", "suggest_after_transcription")
THRESHOLD_DEFAULT, THRESHOLD_MIN, THRESHOLD_MAX = 5, 2, 50
MAX_RUNS_PER_CHANGE = 50   # a big import still gets summaries, but one change can't queue without end
REVIEW_LINKS = 100         # interviews listed (and counted) in a review task
STALE_AFTER = timedelta(minutes=20)
TRANSCRIBED = "audio"      # transcripts.source of a recording transcribed on this server (app/transcription/jobs.py)


class AutomationError(ValueError):
    """Something an owner asked for that can't be done; the message says why."""


def now() -> datetime:
    return datetime.now(timezone.utc)


# --- settings -----------------------------------------------------------------------------------------------------

def settings(db: Session, workspace_id: uuid.UUID) -> AutomationSettings:
    """The workspace's settings, or unsaved defaults (everything off) when the owners never saved any."""
    s = db.get(AutomationSettings, workspace_id)
    if s is None:
        s = AutomationSettings(workspace_id=workspace_id, summary_on_upload=False, suggest_after_transcription=False,
                               urgent_on=False, urgent_notify="owners", review_on=False,
                               review_threshold=THRESHOLD_DEFAULT, published_on=False, published_notify="everyone")
    return s


def has_own_ai(db: Session, workspace_id: uuid.UUID) -> bool:
    """Whether the workspace set up its own AI (a key, or its own AI server). The AI automations need it."""
    from app.ai.providers import workspace_configured
    return workspace_configured(db.get(WorkspaceAISettings, workspace_id))


def live(db: Session, ws: Workspace) -> AutomationSettings | None:
    """The settings when automations may fire in ``ws`` right now (a saved row, the plan includes them, not the
    demo); None otherwise."""
    if get_settings().demo_mode:
        return None
    s = db.get(AutomationSettings, ws.id)
    if s is None or not any(getattr(s, k) for k in SWITCHES):
        return None
    from app import billing
    return s if billing.allows(db, ws, FEATURE) else None


def members(db: Session, ws: Workspace) -> list[tuple[User, str]]:
    return list(db.execute(select(User, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == ws.id)
                           .order_by(func.lower(func.coalesce(User.name, User.email)))).all())


@dataclass
class Change:
    field: str
    old: object
    new: object


def save(db: Session, ws: Workspace, user: User, form: dict) -> list[Change]:
    """Apply what the owner chose on the page. Raises AutomationError; returns what changed. The caller audits and
    commits. ``form`` holds the page's fields as strings (a ticked box is "on")."""
    s = db.get(AutomationSettings, ws.id)
    current = settings(db, ws.id)
    people = {u.id for u, _ in members(db, ws)}

    def person(name: str) -> uuid.UUID | None:
        raw = (form.get(name) or "").strip()
        if not raw:
            return None
        try:
            pid = uuid.UUID(raw)
        except ValueError:
            raise AutomationError("Pick a person from this workspace.")
        if pid not in people:
            raise AutomationError("Pick a person from this workspace.")
        return pid

    def audience(name: str, default: str) -> str:
        a = (form.get(name) or default).strip()
        if a not in AUDIENCES:
            raise AutomationError("Choose who hears about it.")
        return a

    want = {k: form.get(k) == "on" for k in SWITCHES}
    want["urgent_notify"] = audience("urgent_notify", current.urgent_notify)
    want["urgent_person"] = person("urgent_person")
    want["published_notify"] = audience("published_notify", current.published_notify)
    want["published_person"] = person("published_person")
    want["review_person"] = person("review_person")
    tag_raw = (form.get("urgent_tag_id") or "").strip()
    tag = None
    if tag_raw:
        try:
            tag = db.get(Tag, uuid.UUID(tag_raw))
        except ValueError:
            tag = None
        if tag is None or tag.workspace_id != ws.id:
            raise AutomationError("Pick a tag from this workspace.")
    want["urgent_tag_id"] = tag.id if tag else None
    try:
        want["review_threshold"] = int(form.get("review_threshold") or current.review_threshold)
    except ValueError:
        raise AutomationError("The number of interviews must be a whole number.")
    if not THRESHOLD_MIN <= want["review_threshold"] <= THRESHOLD_MAX:
        raise AutomationError(f"The number of interviews must be between {THRESHOLD_MIN} and {THRESHOLD_MAX}.")
    if want["urgent_on"] and want["urgent_tag_id"] is None:
        raise AutomationError("Choose which tag is urgent.")
    for on, notify, who in (("urgent_on", "urgent_notify", "urgent_person"),
                            ("published_on", "published_notify", "published_person")):
        if want[on] and want[notify] == "person" and want[who] is None:
            raise AutomationError("Choose the person who hears about it.")

    changes = [Change(k, getattr(current, k), v) for k, v in want.items() if getattr(current, k) != v]
    if not changes:
        return []
    from app import billing
    if any(c.field in SWITCHES and c.new for c in changes) and not billing.allows(db, ws, FEATURE):
        raise AutomationError(billing.feature_problem(db, ws, FEATURE) or "Your plan doesn't include automations.")
    if s is None:
        s = current
        db.add(s)
    for c in changes:
        setattr(s, c.field, c.new)
    s.updated_by, s.updated_at = user.id, now()
    db.flush()
    return changes


def turn_off(db: Session, ws: Workspace, user: User, key: str) -> bool:
    """Switch one automation off (always allowed, whatever the plan). The caller audits and commits."""
    s = db.get(AutomationSettings, ws.id)
    if key not in SWITCHES or s is None or not getattr(s, key):
        return False
    setattr(s, key, False)
    s.updated_by, s.updated_at = user.id, now()
    return True


# --- who hears about it -------------------------------------------------------------------------------------------

def _owners(db: Session, ws_id: uuid.UUID) -> set[uuid.UUID]:
    return set(db.scalars(select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == ws_id,
                                                                WorkspaceMember.role == "owner")))


def recipients(db: Session, project: Project, audience: str, person_id: uuid.UUID | None) -> list[User]:
    """The people to tell, only ever among those who can see ``project`` (a private project's people)."""
    from app import comments
    people = comments.people(db, project)
    if audience == "everyone":
        return people
    if audience == "person":
        return [u for u in people if u.id == person_id]
    owners = _owners(db, project.workspace_id)
    return [u for u in people if u.id in owners]


def _tell(db: Session, users: list[User], project: Project, kind: str, actor_id: uuid.UUID | None, **points) -> int:
    from app import comments
    n = 0
    for u in users:
        if actor_id is not None and u.id == actor_id:
            continue  # their own doing
        comments._notify(db, u.id, project.id, kind, None, actor_id=actor_id, **points)
        n += 1
    return n


def _already(db: Session, user_ids, kind: str, **point) -> set[uuid.UUID]:
    (col, value), = point.items()
    return set(db.scalars(select(Notification.user_id).where(Notification.kind == kind,
                                                             getattr(Notification, col) == value,
                                                             Notification.user_id.in_(list(user_ids)))))


# --- hooks --------------------------------------------------------------------------------------------------------

def on_commit(session: Session, events: list) -> None:
    """Called from webhooks' before_commit hook with the change's events: ("interview.added", transcript, None) and
    ("highlight.tagged", highlight, (tag, by_rule)). Everything it adds is saved with the change."""
    if get_settings().demo_mode or session.info.get("no_automation") or not events:
        return
    projects: dict = {}
    ws_live: dict = {}

    def where(obj) -> tuple[Project | None, AutomationSettings | None]:
        p = projects.get(obj.project_id) or session.get(Project, obj.project_id)
        if p is None:
            return None, None
        projects[p.id] = p
        if p.workspace_id not in ws_live:
            ws = session.get(Workspace, p.workspace_id)
            ws_live[p.workspace_id] = live(session, ws) if ws is not None else None
        return p, ws_live[p.workspace_id]

    actor = session.info.get("actor_id")
    queued = 0
    seen: set = set()
    themes: dict = {}
    with session.no_autoflush:
        for kind, obj, extra in events:
            st = inspect(obj)
            if st.deleted or st.was_deleted or obj.id is None:
                continue
            key = (kind, obj.id, extra[0].id if extra else None)
            if key in seen:
                continue
            seen.add(key)
            p, s = where(obj)
            if s is None:
                continue
            if kind == "interview.added":
                if queued < MAX_RUNS_PER_CHANGE:
                    queued += _queue_ai(session, s, p, obj)
                continue
            tag = extra[0]
            if s.urgent_on and s.urgent_tag_id == tag.id:
                _urgent(session, s, p, obj, tag, actor)
            if s.review_on:
                themes[(p.id, tag.id)] = (p, tag, s)
        for p, tag, s in themes.values():
            _review(session, s, p, tag, actor)


def _queue_ai(db: Session, s: AutomationSettings, p: Project, t: Transcript) -> int:
    if not (t.body or "").strip() or not (s.summary_on_upload or s.suggest_after_transcription):
        return 0
    if not has_own_ai(db, p.workspace_id):
        return 0  # never on the server's key; the page says so
    n = 0
    if s.summary_on_upload:
        db.add(AutomationRun(workspace_id=p.workspace_id, project_id=p.id, transcript_id=t.id, kind="summary"))
        n += 1
    if s.suggest_after_transcription and t.source == TRANSCRIBED:
        ws = db.get(Workspace, p.workspace_id)
        if not ws.ai_tag_suggestions:  # otherwise "suggest tags for new interviews" already queued one
            db.add(TagSuggestionRun(project_id=p.id, transcript_id=t.id, trigger="automation", status="queued"))
            n += 1
    return n


def _urgent(db: Session, s: AutomationSettings, p: Project, h: Highlight, tag: Tag, actor) -> None:
    users = recipients(db, p, s.urgent_notify, s.urgent_person)
    done = _already(db, [u.id for u in users], "urgent", highlight_id=h.id) if users else set()
    _tell(db, [u for u in users if u.id not in done], p, "urgent", actor, highlight_id=h.id, tag_id=tag.id)
    from app import webhooks
    _slack(db, p, "automation.urgent", lambda q: webhooks.tagged_data(h, tag, p, by_rule=False, quotes=q))


def _slack(db: Session, p: Project, event: str, make_data) -> None:
    """Hand an automation's event to Slack connections that chose it (app/integrations/slack.py)."""
    from app import webhooks
    webhooks.emit(db, db.get(Workspace, p.workspace_id), p, event, make_data)


def interviews_with(db: Session, project_id: uuid.UUID, tag_id: uuid.UUID) -> list[uuid.UUID]:
    """Interviews of the project that have a highlight with the tag, oldest first."""
    first = (select(Highlight.transcript_id, func.min(Highlight.created_at).label("at"))
             .join(HighlightTag, HighlightTag.highlight_id == Highlight.id)
             .where(Highlight.project_id == project_id, HighlightTag.tag_id == tag_id,
                    Highlight.transcript_id.isnot(None))
             .group_by(Highlight.transcript_id).subquery())
    return list(db.scalars(select(first.c.transcript_id).order_by(first.c.at, first.c.transcript_id)))


def _review(db: Session, s: AutomationSettings, p: Project, tag: Tag, actor) -> None:
    ids = interviews_with(db, p.id, tag.id)
    if len(ids) < s.review_threshold:
        return
    claimed = db.execute(insert(AutomationThemeReview).values(project_id=p.id, tag_id=tag.id, interviews=len(ids))
                         .on_conflict_do_nothing().returning(AutomationThemeReview.tag_id)).first()
    if claimed is None:
        return  # this tag already made its review task in this project
    if s.review_person is not None:
        users = recipients(db, p, "person", s.review_person)
    else:
        users = recipients(db, p, "owners", None)
    # A review task is for the chosen person even when they tagged the last highlight themselves.
    _tell(db, users, p, "review", None, tag_id=tag.id, transcript_ids=ids[:REVIEW_LINKS])
    from app import webhooks
    _slack(db, p, "automation.review", lambda q: {"tag": {"id": str(tag.id), "name": tag.name},
                                                  "interviews": len(ids), "project": webhooks._project(p)})


def report_published(db: Session, ws: Workspace, p: Project, r: Report, actor_id: uuid.UUID | None) -> int:
    """Tell the chosen people that ``r`` was marked published (once each). The caller commits."""
    s = live(db, ws)
    if s is None or not s.published_on:
        return 0
    users = recipients(db, p, s.published_notify, s.published_person)
    done = _already(db, [u.id for u in users], "published", report_id=r.id) if users else set()
    return _tell(db, [u for u in users if u.id not in done], p, "published", actor_id, report_id=r.id)


def suggest_still_on(db: Session, ws: Workspace) -> str | None:
    """Why a tag suggestion run this automation queued must not run now (None when it may)."""
    s = live(db, ws)
    if s is None or not s.suggest_after_transcription:
        return "Not run: suggested tags after transcription was turned off before this interview's turn."
    if not has_own_ai(db, ws.id):
        return "Not run: the workspace has no AI key of its own."
    return None


# --- the AI queue -------------------------------------------------------------------------------------------------

def run_due(db: Session, limit: int = 5) -> int:
    """Run queued automation work, oldest first. Safe in more than one process at once. Returns how many ran."""
    db.execute(update(AutomationRun)
               .where(AutomationRun.status == "running", AutomationRun.started_at < now() - STALE_AFTER)
               .values(status="failed", finished_at=now(),
                       error="The server stopped before this was done."))
    db.commit()
    n = 0
    from app.ai.providers import down_workspaces
    while n < limit:
        run = db.scalar(select(AutomationRun).where(AutomationRun.status == "queued",
                                                    AutomationRun.workspace_id.not_in(down_workspaces()))
                        .order_by(AutomationRun.created_at).limit(1).with_for_update(skip_locked=True))
        if run is None:
            break
        run.status, run.started_at = "running", now()
        db.commit()
        n += 1
        _run_one(db, run.id)
    return n


def _finish(db: Session, run_id: uuid.UUID, status: str, error: str | None = None, result_id=None) -> None:
    run = db.get(AutomationRun, run_id)
    if run is None:
        return
    run.status, run.finished_at, run.error, run.result_id = status, now(), (error or None) and error[:1000], result_id
    db.commit()


def _run_one(db: Session, run_id: uuid.UUID) -> None:
    from app import billing
    from app.ai import analysis
    from app.ai.providers import AIError
    run = db.get(AutomationRun, run_id)
    ws = db.get(Workspace, run.workspace_id)
    t = db.get(Transcript, run.transcript_id)
    s = live(db, ws)
    if s is None or not s.summary_on_upload:
        return _finish(db, run_id, "skipped", "Not run: summary on upload was turned off before this interview's turn.")
    if not has_own_ai(db, ws.id):
        return _finish(db, run_id, "skipped", "Not run: the workspace has no AI key of its own.")
    if billing.enabled() and not billing.state(db, ws).writable:
        return _finish(db, run_id, "skipped", "Not run: the workspace is read-only on its current plan.")
    try:
        from app.ai.providers import Released, get_provider, note_down
        result = analysis.summarize(db, t, provider=Released(db, get_provider(db, ws.id)))
    except AIError as e:
        db.rollback()
        note_down(ws.id, e)
        return _finish(db, run_id, "failed", e.message)
    except Exception:  # noqa: BLE001  (one bad run mustn't stop the queue)
        db.rollback()
        log.exception("automation run failed")
        return _finish(db, run_id, "failed", "Something went wrong on the server while making the summary.")
    _finish(db, run_id, "done", result_id=result.id)


def recent_runs(db: Session, workspace_id: uuid.UUID, hidden=(), limit: int = 10) -> list[tuple[AutomationRun, Transcript]]:
    q = (select(AutomationRun, Transcript).join(Transcript, Transcript.id == AutomationRun.transcript_id)
         .where(AutomationRun.workspace_id == workspace_id))
    if hidden:
        q = q.where(AutomationRun.project_id.notin_(list(hidden)))
    return list(db.execute(q.order_by(AutomationRun.created_at.desc()).limit(limit)).all())


_thread: threading.Thread | None = None
_stop = threading.Event()


def _loop(interval: float) -> None:
    from app.db import SessionLocal
    while not _stop.wait(interval):
        try:
            with SessionLocal() as db:
                db.info["no_automation"] = True
                while run_due(db) and not _stop.is_set():
                    pass
        except Exception:  # noqa: BLE001  (keep the thread alive; the next round tries again)
            log.exception("automation runner failed")


def start_background(interval: float = 15) -> bool:
    global _thread
    s = get_settings()
    if s.demo_mode or not s.automations_background or (_thread and _thread.is_alive()):
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(interval,), name="automations", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()

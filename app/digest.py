"""The weekly research digest: an optional email about what's new in a workspace (master plan step 58).

Owners turn it on under the workspace's Settings and choose who gets it (everyone, owners and editors, or owners
only), how often (every week or every two weeks) and on which weekday. It goes out from SEND_HOUR (UTC) on that day.
Each person sees only the projects they can see (a private project only reaches its members and the owners), can
stop it from the email's own link or from their email settings, and gets nothing when nothing is new.

What it says, per project, for the days since the last one: new interviews, highlights, reports and decision
notes; the tags most used on the new highlights, each with how many interviews and participants they come from
(app/spread.py, so one talkative participant can't look like many); tags that came back after a quiet month; and
decision notes still proposed, naming the ones the reader owns. Quotes and interview names only appear when an
owner allowed quotes in emails (notify_email.quotes_allowed); by default the digest has names of projects, tags,
reports and decision notes, counts and links, and no interview text.

Plans: the "digest" feature, on Team and Business (and in the trial); every self-hosted server. It needs email set
up (app/mail.py). A background thread looks once an hour (``start_background``); ``last_sent_on`` is claimed with
an UPDATE and each person's copy is recorded in digest_sends, so two servers, or a restart, never send it twice.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import auth, billing, mail, notify_email, spread, workspace_rules
from app.config import get_settings
from app.db import SessionLocal
from app.models import (Decision, DigestSend, Highlight, HighlightTag, Project, Report, Tag, Transcript, User,
                        Workspace, WorkspaceEmailSettings, WorkspaceMember)

log = logging.getLogger(__name__)

FEATURE = "digest"
SEND_HOUR = 6            # UTC: 15:00 in Seoul, 07:00 in London, 01:00 in New York
INTERVAL_SECONDS = 3600
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
AUDIENCES = {"everyone": "Everyone in the workspace", "editors": "Owners and editors", "owners": "Owners only"}
EVERY = {7: "Every week", 14: "Every two weeks"}
QUIET = timedelta(days=28)   # a tag with no new highlights for this long "comes back"
MAX_PROJECTS = 10
MAX_TAGS = 4
MAX_QUOTES = 3
MAX_TITLES = 5


def now() -> datetime:
    return datetime.now(timezone.utc)


def in_audience(role: str | None, audience: str) -> bool:
    if role is None:
        return False
    if audience == "owners":
        return role == "owner"
    if audience == "editors":
        return role in ("owner", "editor")
    return True


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


def _short(text: str, most: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


# --- what's new in one project -----------------------------------------------------------------------

@dataclass
class ProjectNews:
    project: Project
    interviews: int = 0
    highlights: int = 0
    reports: int = 0
    decisions: int = 0
    themes: list[tuple[str, spread.Spread]] = field(default_factory=list)
    back: list[str] = field(default_factory=list)
    waiting: int = 0
    mine: list[str] = field(default_factory=list)          # titles of proposed notes the reader owns
    titles: list[str] = field(default_factory=list)        # new interviews (only with quotes allowed)
    quotes: list[tuple[str, str]] = field(default_factory=list)  # (quote, interview) (only with quotes allowed)

    @property
    def anything_new(self) -> bool:
        return bool(self.interviews or self.highlights or self.reports or self.decisions)


def _count(db: Session, model, project_id, since, until) -> int:
    return db.scalar(select(func.count()).select_from(model).where(
        model.project_id == project_id, model.created_at >= since, model.created_at < until)) or 0


def project_news(db: Session, p: Project, user: User, since: datetime, until: datetime, quotes: bool) -> ProjectNews:
    news = ProjectNews(p, interviews=_count(db, Transcript, p.id, since, until),
                       highlights=_count(db, Highlight, p.id, since, until),
                       reports=_count(db, Report, p.id, since, until),
                       decisions=_count(db, Decision, p.id, since, until))
    new_hl = (Highlight.project_id == p.id, Highlight.created_at >= since, Highlight.created_at < until)
    if news.highlights:
        top = db.execute(select(Tag.id, Tag.name, func.count(Highlight.id).label("n"))
                         .join(HighlightTag, HighlightTag.tag_id == Tag.id)
                         .join(Highlight, Highlight.id == HighlightTag.highlight_id)
                         .where(*new_hl).group_by(Tag.id, Tag.name)
                         .order_by(func.count(Highlight.id).desc(), Tag.name)).all()
        for tag_id, name, _ in top[:MAX_TAGS]:
            sel = (select(Highlight).join(HighlightTag, HighlightTag.highlight_id == Highlight.id)
                   .where(HighlightTag.tag_id == tag_id, *new_hl))
            news.themes.append((name, spread.of_query(db, sel)))
        for tag_id, name, _ in top:
            def tagged(*where):
                return db.scalar(select(func.count()).select_from(Highlight)
                                 .join(HighlightTag, HighlightTag.highlight_id == Highlight.id)
                                 .where(HighlightTag.tag_id == tag_id, Highlight.project_id == p.id, *where)) or 0
            quiet = tagged(Highlight.created_at >= since - QUIET, Highlight.created_at < since)
            if quiet == 0 and tagged(Highlight.created_at < since - QUIET) > 0:
                news.back.append(name)
    proposed = select(Decision).where(Decision.project_id == p.id, Decision.status == "proposed")
    news.waiting = db.scalar(select(func.count()).select_from(proposed.subquery())) or 0
    news.mine = [d.title for d in db.scalars(proposed.where(Decision.owner_id == user.id)
                                             .order_by(Decision.created_at))]
    if quotes:
        news.titles = list(db.scalars(select(Transcript.title).where(
            Transcript.project_id == p.id, Transcript.created_at >= since, Transcript.created_at < until)
            .order_by(Transcript.created_at).limit(MAX_TITLES)))
        rows = db.execute(select(Highlight.text, Transcript.title)
                          .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
                          .where(*new_hl).order_by(Highlight.created_at.desc()).limit(MAX_QUOTES)).all()
        news.quotes = [(_short(text, 200), title or "") for text, title in rows]
    return news


def _project_lines(news: ProjectNews) -> list[str]:
    lines = []
    made = [x for x in (news.interviews and _n(news.interviews, "new interview"),
                        news.highlights and _n(news.highlights, "new highlight"),
                        news.reports and _n(news.reports, "new report"),
                        news.decisions and _n(news.decisions, "new decision note")) if x]
    if made:
        lines.append(", ".join(made))
    if news.titles:
        more = news.interviews - len(news.titles)
        lines.append("Interviews: " + "; ".join(news.titles) + (f"; and {more} more" if more > 0 else ""))
    if news.themes:
        lines.append("Most tagged: " + "; ".join(f"{name} ({s.label})" for name, s in news.themes))
    if news.back:
        lines.append("Back after a quiet month: " + ", ".join(news.back[:MAX_TAGS]))
    if news.waiting:
        w = f"Decision notes still proposed: {news.waiting}"
        if news.mine:
            w += ". Yours: " + "; ".join(f"“{_short(t, 80)}”" for t in news.mine[:MAX_TITLES])
        lines.append(w)
    for q, title in news.quotes:
        lines.append(f"“{q}”" + (f" ({title})" if title else ""))
    return lines


# --- one person's digest ------------------------------------------------------------------------------

def _span(since: datetime, until: datetime) -> str:
    a, b = since.date(), (until - timedelta(seconds=1)).date()
    if a.month == b.month and a.year == b.year:
        return f"{a.day} to {b.day} {b.strftime('%B')}"
    return f"{a.day} {a.strftime('%B')} to {b.day} {b.strftime('%B')}"


def build(db: Session, ws: Workspace, user: User, role: str | None, settings: WorkspaceEmailSettings,
          until: datetime, *, preview: bool = False) -> tuple[str, str, dict[str, str]] | None:
    """(subject, body, headers) of ``user``'s digest of ``ws`` for the days before ``until``; None when nothing in
    the projects they can see is new."""
    since = until - timedelta(days=settings.digest_every_days)
    quotes = bool(settings.email_quotes)
    projects = db.scalars(select(Project).where(Project.workspace_id == ws.id)
                          .order_by(Project.updated_at.desc(), Project.name)).all()
    seen = [p for p in projects if auth.can_see_project(db, user, p, role)]
    news = [n for n in (project_news(db, p, user, since, until, quotes) for p in seen) if n.anything_new]
    if not news:
        return None
    news.sort(key=lambda n: -(n.interviews * 10 + n.highlights + n.reports * 5 + n.decisions * 5))
    shown, rest = news[:MAX_PROJECTS], news[MAX_PROJECTS:]
    interviews, highlights = sum(n.interviews for n in news), sum(n.highlights for n in news)
    app_name = get_settings().app_name
    period = "this week" if settings.digest_every_days == 7 else "the last two weeks"
    counts = [x for x in (interviews and _n(interviews, "new interview"),
                          highlights and _n(highlights, "new highlight")) if x]
    subject = f"{ws.name} {period}" + (f": {', '.join(counts)}" if counts else "")
    if preview:
        subject = "Preview: " + subject
    parts = [f"Hi {user.name or ''},".replace("Hi ,", "Hi,"), "",
             f"Here's what's new in {ws.name} from {_span(since, until)}.", ""]
    for n in shown:
        parts.append(n.project.name)
        parts.extend(f"- {line}" for line in _project_lines(n))
        parts.append(mail.link(f"/p/{n.project.id}"))
        parts.append("")
    if rest:
        parts += [f"And {_n(len(rest), 'more project')} with something new: {mail.link(f'/w/{ws.slug}')}", ""]
    from app import comments
    unread = comments.unread_count(db, user)
    if unread:
        parts += [f"Your inbox has {_n(unread, 'new item')}: {mail.link('/inbox')}", ""]
    if not quotes:
        parts += [f"Quotes and interview names stay in {app_name}: an owner of {ws.name} can allow them in "
                  "emails under Settings.", ""]
    why = ("you asked for a preview of this digest" if preview
           else f"an owner of {ws.name} turned on its digest")
    end, headers = notify_email.footer(db, user.id, f"digest-{ws.id.hex}", why)
    return subject, "\n".join(parts) + end, headers


# --- sending --------------------------------------------------------------------------------------------

def enabled() -> bool:
    return mail.enabled()


def due(s: WorkspaceEmailSettings, at: datetime) -> bool:
    today = at.date()
    if not s.digest_enabled or today.weekday() != s.digest_weekday or at.hour < SEND_HOUR:
        return False
    return s.last_sent_on is None or (today - s.last_sent_on).days >= s.digest_every_days


def _claim(db: Session, s: WorkspaceEmailSettings, today: date) -> bool:
    """Mark today's digest of this workspace as going out. False if another run already took it."""
    q = (update(WorkspaceEmailSettings).where(WorkspaceEmailSettings.workspace_id == s.workspace_id,
                                              WorkspaceEmailSettings.digest_enabled.is_(True)))
    if s.last_sent_on is None:
        q = q.where(WorkspaceEmailSettings.last_sent_on.is_(None))
    else:
        q = q.where(WorkspaceEmailSettings.last_sent_on == s.last_sent_on)
    done = db.execute(q.values(last_sent_on=today).returning(WorkspaceEmailSettings.workspace_id)).first()
    return done is not None


def recipients(db: Session, ws: Workspace, s: WorkspaceEmailSettings) -> list[tuple[User, str]]:
    rows = db.execute(select(User, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                      .where(WorkspaceMember.workspace_id == ws.id).order_by(User.email)).all()
    return [(u, role) for u, role in rows
            if in_audience(role, s.digest_audience) and u.email_confirmed_at is not None
            and not workspace_rules.closed_to(ws, u)
            and notify_email.wants_digest(db, u.id, ws.id)]


def send_workspace(db: Session, ws: Workspace, s: WorkspaceEmailSettings, at: datetime) -> int:
    """Queue this workspace's digest to everyone who should get it. The caller commits."""
    sent = 0
    for user, role in recipients(db, ws, s):
        msg = build(db, ws, user, role, s, at)
        if msg is None:
            continue
        got = db.execute(insert(DigestSend).values(workspace_id=ws.id, user_id=user.id,
                                                   period_key=at.date().isoformat())
                         .on_conflict_do_nothing().returning(DigestSend.user_id)).first()
        if got is None:
            continue
        mail.queue(db, user.email, *msg)
        sent += 1
    return sent


def run(db: Session, at: datetime | None = None) -> int:
    """Send every digest that is due. Returns how many emails were queued; the caller commits."""
    if not enabled():
        return 0
    at = at or now()
    sent = 0
    for s in db.scalars(select(WorkspaceEmailSettings).where(WorkspaceEmailSettings.digest_enabled.is_(True))).all():
        if not due(s, at):
            continue
        ws = db.get(Workspace, s.workspace_id)
        if ws is None or not billing.allows(db, ws, FEATURE):
            continue
        if not _claim(db, s, at.date()):
            continue
        # every copy covers the same days, up to SEND_HOUR today, however late in the day this run is
        cut = datetime(at.year, at.month, at.day, SEND_HOUR, tzinfo=timezone.utc)
        sent += send_workspace(db, ws, s, cut)
    return sent


def preview(db: Session, ws: Workspace, user: User, role: str) -> bool:
    """Email the owner who asked their own copy of the digest as it would go out now. False if nothing is new."""
    s = notify_email.workspace_settings(db, ws.id)
    msg = build(db, ws, user, role, s, now(), preview=True)
    if msg is None:
        return False
    mail.queue(db, user.email, *msg)
    return True


def next_send(s: WorkspaceEmailSettings, at: datetime | None = None) -> date | None:
    """The day the next digest goes out, for the settings page (None while it is off)."""
    if not s.digest_enabled:
        return None
    at = at or now()
    for i in range(15):
        d = at.date() + timedelta(days=i)
        moment = max(at, datetime(d.year, d.month, d.day, SEND_HOUR, tzinfo=timezone.utc))
        if due(s, moment):
            return d
    return None


# --- background check --------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def run_once() -> int:
    with SessionLocal() as db:
        n = run(db)
        db.commit()
        return n


def _loop(first_delay: float) -> None:
    wait = first_delay
    while not _stop.wait(wait):
        try:
            run_once()
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Digest check crashed")
        wait = INTERVAL_SECONDS


def start_background(first_delay: float = 180) -> bool:
    global _thread
    if not enabled():
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="digest", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()


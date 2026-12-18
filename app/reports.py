"""Research reports: a write-up built from a project's highlights, read in Vaundro and exported as PDF.

A report has free-text sections (summary, objectives, limitations, recommendations), findings in order, and quotes.
Every quote is a highlight from the same project, used either under a finding, as evidence for it ("supports") or
against it ("contradicts"), or in the report's own list of quotes. Participants and sources are worked out from the
quotes, never typed, so they can't disagree with the evidence.

Counts come from app/spread.py ("6 highlights · 4 interviews · 3 participants"), the same as every other place
that counts evidence, so one talkative participant can't make a finding look widespread.

A quote's words, interview and participant are copied in when it is added. While the highlight exists, the report
shows it as it is today (a corrected transcript title, a participant renamed); once it is deleted, the copy is
shown, marked as removed from the project, and it no longer counts toward the numbers.

Reports are private to the people who can see the project, unless someone shares one with a link
(app/report_shares.py: Team and Business, off until a workspace owner turns it on).

Editing together (master plan step 42): several editors can work on one report at once. Each section, and each
finding's title and text, is saved only if it is still what the editor started from, or if they didn't touch it;
when two people changed the same field, nothing of either is lost: the other person's version stays saved and the
editor gets theirs back to merge (``save`` and ``edit_finding`` return the conflicts). Every section and finding
keeps who changed it last (``reports.edited``, ``report_findings.updated_by``), and version history
(app/versions.py) keeps the rest. Templates (app/report_templates.py) start a report with sections and findings.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import spread
from app.models import Highlight, Project, Report, ReportFinding, ReportQuote, Transcript, User
from app.recording import play_link

TITLE_MAX = 300
SECTION_MAX = 20_000
FINDING_TITLE_MAX = 300
FINDING_BODY_MAX = 10_000
MAX_FINDINGS = 60
MAX_QUOTES = 400
SECTIONS = ("summary", "objectives", "limitations", "recommendations")
LABELS = {"title": "Title", "summary": "Summary", "objectives": "Objectives", "limitations": "Limitations",
          "recommendations": "Recommendations", "body": "What it means"}
STANCES = ("supports", "contradicts")


class ReportError(ValueError):
    """Something a person asked for that can't be done; the message says why in plain words."""


def _clean(text: str | None, most: int) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > most:
        raise ReportError(f"That is longer than {most:,} characters.")
    return text


def _title(text: str | None, most: int = TITLE_MAX) -> str:
    text = " ".join((text or "").split())
    if not text:
        raise ReportError("Give it a title.")
    if len(text) > most:
        raise ReportError(f"Keep the title under {most:,} characters.")
    return text


def _touch(db: Session, report: Report) -> None:
    report.updated_at = func.now()


# --- reading ------------------------------------------------------------------------------------

def list_for(db: Session, project_id: uuid.UUID) -> list[tuple[Report, int, int]]:
    """(report, findings, quotes) for a project's reports, the most recently changed first."""
    findings = (select(ReportFinding.report_id, func.count().label("n")).group_by(ReportFinding.report_id)
                .subquery())
    quotes = select(ReportQuote.report_id, func.count().label("n")).group_by(ReportQuote.report_id).subquery()
    rows = db.execute(
        select(Report, func.coalesce(findings.c.n, 0), func.coalesce(quotes.c.n, 0))
        .outerjoin(findings, findings.c.report_id == Report.id)
        .outerjoin(quotes, quotes.c.report_id == Report.id)
        .where(Report.project_id == project_id)
        .order_by(Report.updated_at.desc(), Report.id)).all()
    return [(r, int(f), int(q)) for r, f, q in rows]


def get(db: Session, project_id: uuid.UUID, report_id: uuid.UUID) -> Report | None:
    r = db.get(Report, report_id)
    return r if r is not None and r.project_id == project_id else None


@dataclass
class Source:
    n: int
    title: str
    participant: str | None
    interview_date: date | None
    transcript_id: uuid.UUID | None   # None: the interview was deleted, or the quote never had one
    quotes: int = 0

    @property
    def label(self) -> str:
        return f"S{self.n}"


@dataclass
class QuoteView:
    q: ReportQuote
    text: str
    removed: bool                     # the highlight was deleted from the project
    source: Source | None             # None: an imported quote that isn't linked to an interview
    start_ms: int | None = None
    link: str | None = None           # opens the quote in its transcript (relative to the app)
    play: str | None = None           # plays it in the team's own recording

    @property
    def stance(self) -> str:
        return self.q.stance

    @property
    def attribution(self) -> str:
        """'Mina Park, Onboarding call, 3 Dec 2026' (the parts that are known)."""
        if self.source is None:
            return "Not linked to an interview"
        parts = [self.source.participant, self.source.title, _day(self.source.interview_date)]
        return ", ".join(p for p in parts if p)


@dataclass
class FindingView:
    f: ReportFinding
    n: int
    supports: list[QuoteView] = field(default_factory=list)
    contradicts: list[QuoteView] = field(default_factory=list)
    support_spread: spread.Spread = field(default_factory=spread.Spread)
    against_spread: spread.Spread = field(default_factory=spread.Spread)


@dataclass
class Participant:
    name: str | None                   # None: an interview with no participant name
    interviews: list[str]
    quotes: int


@dataclass
class ReportView:
    report: Report
    findings: list[FindingView]
    quotes: list[QuoteView]           # the report's own quotes, under no finding
    sources: list[Source]
    participants: list[Participant]
    total: spread.Spread              # every quote still in the project, each highlight once
    removed: int                      # quotes whose highlight was deleted

    @property
    def empty(self) -> bool:
        r = self.report
        return not (self.findings or self.quotes or any(getattr(r, s) for s in SECTIONS))


def _day(d: date | None) -> str:
    return f"{d.day} {d:%b %Y}" if d else ""


def citation_link(project_id: uuid.UUID, h: Highlight) -> str | None:
    """The transcript, scrolled to the quote and marked (the same address search results use)."""
    if h.transcript_id is None:
        return None
    if h.start_offset is not None and h.end_offset is not None and h.start_offset < h.end_offset:
        return f"/p/{project_id}/t/{h.transcript_id}?at={h.start_offset}-{h.end_offset}#found"
    return f"/p/{project_id}/t/{h.transcript_id}#h-{h.id}"


def view(db: Session, project: Project, report: Report) -> ReportView:
    findings = db.scalars(select(ReportFinding).where(ReportFinding.report_id == report.id)
                          .order_by(ReportFinding.position, ReportFinding.created_at)).all()
    quotes = db.scalars(select(ReportQuote).where(ReportQuote.report_id == report.id)
                        .order_by(ReportQuote.position, ReportQuote.created_at)).all()
    hids = [q.highlight_id for q in quotes if q.highlight_id]
    hl = {h.id: h for h in db.scalars(select(Highlight).where(Highlight.id.in_(hids),
                                                             Highlight.project_id == project.id))} if hids else {}
    tids = {h.transcript_id for h in hl.values() if h.transcript_id}
    tr = {t.id: t for t in db.execute(select(Transcript.id, Transcript.title, Transcript.participant,
                                             Transcript.interview_date, Transcript.recording_url)
                                      .where(Transcript.id.in_(tids))).all()} if tids else {}

    sources: dict[object, Source] = {}

    def source_for(key, title, participant, day, tid) -> Source:
        s = sources.get(key)
        if s is None:
            s = sources[key] = Source(len(sources) + 1, title or "Untitled interview", participant or None, day, tid)
        s.quotes += 1
        return s

    def quote_view(q: ReportQuote) -> QuoteView:
        h = hl.get(q.highlight_id) if q.highlight_id else None
        if h is None:  # deleted from the project: show the copy taken when it was added
            src = (source_for(("gone", q.transcript_title, q.participant), q.transcript_title, q.participant,
                              q.interview_date, None) if q.transcript_title else None)
            return QuoteView(q, q.quote, True, src)
        t = tr.get(h.transcript_id) if h.transcript_id else None
        src = source_for(t.id, t.title, t.participant, t.interview_date, t.id) if t else None
        pl = play_link(t.recording_url, h.start_ms) if t else None
        return QuoteView(q, h.text, False, src, h.start_ms, citation_link(project.id, h), pl.href if pl else None)

    # Number sources in reading order: findings first, then the report's own quotes.
    fviews = [FindingView(f, i) for i, f in enumerate(findings, 1)]
    by_finding = {fv.f.id: fv for fv in fviews}
    loose: list[QuoteView] = []
    ordered = sorted(quotes, key=lambda q: (q.finding_id is None,
                                            by_finding[q.finding_id].n if q.finding_id in by_finding else 0))
    for q in ordered:
        qv = quote_view(q)
        fv = by_finding.get(q.finding_id) if q.finding_id else None
        if fv is None:
            loose.append(qv)
        elif q.stance == "contradicts":
            fv.contradicts.append(qv)
        else:
            fv.supports.append(qv)
    for fv in fviews:
        fv.support_spread = spread.of_highlights(db, project.id, [x.q.highlight_id for x in fv.supports if not x.removed])
        fv.against_spread = spread.of_highlights(db, project.id,
                                                 [x.q.highlight_id for x in fv.contradicts if not x.removed])

    people: dict[str, Participant] = {}
    for s in sources.values():
        if s.transcript_id is None:
            continue
        key = spread.participant_key(s.transcript_id, s.participant)
        p = people.setdefault(key, Participant(s.participant, [], 0))
        p.interviews.append(s.title)
        p.quotes += s.quotes
    named = sorted((p for p in people.values() if p.name), key=lambda p: (-p.quotes, p.name.lower()))
    unnamed = [p for p in people.values() if not p.name]

    return ReportView(report, fviews, loose, list(sources.values()), named + unnamed,
                      spread.of_highlights(db, project.id, list(hl)), sum(1 for q in quotes if q.highlight_id not in hl))


# --- changing ----------------------------------------------------------------------------------

def create(db: Session, project: Project, user_id: uuid.UUID | None, title: str) -> Report:
    r = Report(project_id=project.id, title=_title(title), created_by=user_id)
    db.add(r)
    db.flush()
    return r


# --- editing together ------------------------------------------------------------------------------------

def fingerprint(value: str | None) -> str:
    """A short hash of a field's saved text. Edit forms carry it for each field (``base_<field>``), so a save can
    tell what changed since the editor opened the form."""
    return hashlib.sha256((value or "").encode()).hexdigest()[:20]


def fingerprints(obj, fields) -> dict[str, str]:
    return {f: fingerprint(getattr(obj, f)) for f in fields}


@dataclass
class Conflict:
    """One field that the editor and someone else both changed since the editor opened the form."""
    field: str
    mine: str                     # what the editor sent; not saved
    theirs: str                   # what is saved now
    by: str | None = None         # who saved ``theirs``
    at: datetime | None = None
    finding_id: uuid.UUID | None = None

    @property
    def label(self) -> str:
        if self.field == "title" and self.finding_id:
            return "Finding"
        return LABELS.get(self.field, self.field)


def _merge(obj, field_name: str, new: str, base: dict[str, str] | None) -> str:
    """'save', 'keep' (nothing to do) or 'conflict' for one field. ``base`` None (the API, an old form): save."""
    cur = getattr(obj, field_name) or ""
    if new == cur:
        return "keep"
    if base is None or field_name not in base:
        return "save"
    start = base[field_name]
    if start == fingerprint(cur):       # nobody else changed it
        return "save"
    if start == fingerprint(new):       # this editor didn't change it; someone else did
        return "keep"
    return "conflict"


def _name(db: Session, user_id) -> str | None:
    if not user_id:
        return None
    try:
        u = db.get(User, uuid.UUID(str(user_id)))
    except ValueError:
        return None
    return (u.name or u.email) if u else None


def _stamp(user_id) -> dict:
    return {"by": str(user_id) if user_id else None, "at": datetime.now(timezone.utc).isoformat()}


def save(db: Session, report: Report, title: str, sections: dict[str, str], user_id: uuid.UUID | None = None,
         base: dict[str, str] | None = None) -> list[Conflict]:
    """Save the title and sections. With ``base`` (fingerprints from the form), only what this editor changed is
    written, and a field that someone else also changed since is left as they saved it and returned as a
    conflict. Every field is checked before anything is written, so a bad value saves nothing."""
    wanted = {"title": _title(title)}
    for name in SECTIONS:
        if name in sections:
            wanted[name] = _clean(sections[name], SECTION_MAX)
    conflicts: list[Conflict] = []
    edited = dict(report.edited or {})
    for name, new in wanted.items():
        what = _merge(report, name, new, base)
        if what == "save":
            setattr(report, name, new)
            edited[name] = _stamp(user_id)
        elif what == "conflict":
            who = (report.edited or {}).get(name) or {}
            conflicts.append(Conflict(name, new, getattr(report, name) or "", _name(db, who.get("by")),
                                      _when(who.get("at"))))
    if edited != (report.edited or {}):
        report.edited = edited
        report.updated_by = user_id
        _touch(db, report)
    return conflicts


def _when(raw) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None


@dataclass
class Change:
    by: str | None
    at: datetime | None

    @property
    def text(self) -> str:
        who = self.by or "someone no longer here"
        return f"Changed by {who}, {since(self.at)}" if self.at else f"Changed by {who}"


def since(at: datetime | None) -> str:
    """'just now', '12 min ago', '3 h ago', 'yesterday', '4 Dec'."""
    if at is None:
        return ""
    secs = (datetime.now(timezone.utc) - at).total_seconds()
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        return f"{int(secs // 3600)} h ago"
    if secs < 2 * 86400:
        return "yesterday"
    return f"{at.day} {at:%b %Y}"


def changes(db: Session, report: Report, findings: list[ReportFinding] | None = None) -> dict[str, Change]:
    """Who last changed each section (keys: section names) and finding (keys: 'f-<id>'), for the page."""
    raw = {k: v for k, v in (report.edited or {}).items() if isinstance(v, dict)}
    ids = {v.get("by") for v in raw.values() if v.get("by")}
    ids |= {str(f.updated_by) for f in findings or [] if f.updated_by}
    names: dict[str, str] = {}
    good = []
    for i in ids:
        try:
            good.append(uuid.UUID(str(i)))
        except ValueError:
            continue
    if good:
        names = {str(u.id): (u.name or u.email) for u in db.scalars(select(User).where(User.id.in_(good)))}
    out = {k: Change(names.get(v.get("by") or ""), _when(v.get("at"))) for k, v in raw.items()}
    for f in findings or []:
        if f.updated_at:
            out[f"f-{f.id}"] = Change(names.get(str(f.updated_by)) if f.updated_by else None, f.updated_at)
    return out


def _finding(db: Session, report: Report, finding_id: uuid.UUID) -> ReportFinding:
    f = db.get(ReportFinding, finding_id)
    if f is None or f.report_id != report.id:
        raise LookupError("finding")
    return f


def add_finding(db: Session, report: Report, title: str, body: str = "", user_id: uuid.UUID | None = None
                ) -> ReportFinding:
    n = db.scalar(select(func.count()).select_from(ReportFinding).where(ReportFinding.report_id == report.id)) or 0
    if n >= MAX_FINDINGS:
        raise ReportError(f"A report can have up to {MAX_FINDINGS} findings.")
    top = db.scalar(select(func.max(ReportFinding.position)).where(ReportFinding.report_id == report.id))
    f = ReportFinding(report_id=report.id, position=(top or 0) + 1, title=_title(title, FINDING_TITLE_MAX),
                      body=_clean(body, FINDING_BODY_MAX), updated_by=user_id,
                      updated_at=datetime.now(timezone.utc))
    db.add(f)
    _touch(db, report)
    db.flush()
    return f


def edit_finding(db: Session, report: Report, finding_id: uuid.UUID, title: str, body: str,
                 user_id: uuid.UUID | None = None, base: dict[str, str] | None = None) -> list[Conflict]:
    """Like ``save``, for one finding's title and text."""
    f = _finding(db, report, finding_id)
    wanted = {"title": _title(title, FINDING_TITLE_MAX), "body": _clean(body, FINDING_BODY_MAX)}
    conflicts, saved = [], False
    for name, new in wanted.items():
        what = _merge(f, name, new, base)
        if what == "save":
            setattr(f, name, new)
            saved = True
        elif what == "conflict":
            conflicts.append(Conflict(name, new, getattr(f, name) or "", _name(db, f.updated_by), f.updated_at,
                                      finding_id=f.id))
    if saved:
        f.updated_by, f.updated_at = user_id, datetime.now(timezone.utc)
        _touch(db, report)
    return conflicts


def delete_finding(db: Session, report: Report, finding_id: uuid.UUID) -> None:
    """The finding goes, and so do the quotes filed under it (the highlights themselves stay in the project)."""
    db.delete(_finding(db, report, finding_id))
    _touch(db, report)


def move_finding(db: Session, report: Report, finding_id: uuid.UUID, step: int) -> None:
    rows = db.scalars(select(ReportFinding).where(ReportFinding.report_id == report.id)
                      .order_by(ReportFinding.position, ReportFinding.created_at)).all()
    i = next((k for k, f in enumerate(rows) if f.id == finding_id), None)
    if i is None:
        raise LookupError("finding")
    j = i + (1 if step > 0 else -1)
    if 0 <= j < len(rows):
        rows[i], rows[j] = rows[j], rows[i]
    for k, f in enumerate(rows, 1):
        f.position = k
    _touch(db, report)


def add_quotes(db: Session, report: Report, project_id: uuid.UUID, highlight_ids: list[uuid.UUID],
               finding_id: uuid.UUID | None, stance: str) -> tuple[int, int]:
    """Add highlights of this project as quotes. Returns (added, already there). Ids from other projects are
    ignored, the same as ids that don't exist."""
    if stance not in STANCES:
        stance = "supports"
    if finding_id is not None:
        _finding(db, report, finding_id)
    else:
        stance = "supports"  # the report's own quotes are not for or against anything
    wanted = list(dict.fromkeys(highlight_ids))
    rows = db.execute(select(Highlight, Transcript.title, Transcript.participant, Transcript.interview_date)
                      .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
                      .where(Highlight.project_id == project_id, Highlight.id.in_(wanted))).all() if wanted else []
    found = {h.id: (h, t, p, d) for h, t, p, d in rows}
    here = set(db.scalars(select(ReportQuote.highlight_id).where(
        ReportQuote.report_id == report.id, ReportQuote.highlight_id.in_(list(found)),
        ReportQuote.finding_id.is_(None) if finding_id is None else ReportQuote.finding_id == finding_id)))
    new = [i for i in wanted if i in found and i not in here]
    total = db.scalar(select(func.count()).select_from(ReportQuote).where(ReportQuote.report_id == report.id)) or 0
    if total + len(new) > MAX_QUOTES:
        raise ReportError(f"A report can have up to {MAX_QUOTES} quotes; this one has {total}.")
    top = db.scalar(select(func.max(ReportQuote.position)).where(ReportQuote.report_id == report.id)) or 0
    for k, i in enumerate(new, 1):
        h, title, participant, day = found[i]
        db.add(ReportQuote(report_id=report.id, finding_id=finding_id, highlight_id=h.id, stance=stance,
                           position=top + k, quote=h.text, transcript_title=title, participant=participant,
                           interview_date=day))
    if new:
        _touch(db, report)
    return len(new), len([i for i in wanted if i in here])


def _quote(db: Session, report: Report, quote_id: uuid.UUID) -> ReportQuote:
    q = db.get(ReportQuote, quote_id)
    if q is None or q.report_id != report.id:
        raise LookupError("quote")
    return q


def remove_quote(db: Session, report: Report, quote_id: uuid.UUID) -> None:
    db.delete(_quote(db, report, quote_id))
    _touch(db, report)


def set_stance(db: Session, report: Report, quote_id: uuid.UUID, stance: str) -> None:
    q = _quote(db, report, quote_id)
    if stance not in STANCES or q.finding_id is None:
        raise ReportError("Only a finding's quotes can be for or against it.")
    q.stance = stance
    _touch(db, report)


def delete(db: Session, report: Report) -> None:
    db.delete(report)


def used_in(db: Session, report_id: uuid.UUID) -> set[uuid.UUID]:
    """Highlights already somewhere in a report, for the picker."""
    return set(db.scalars(select(ReportQuote.highlight_id).where(ReportQuote.report_id == report_id,
                                                                  ReportQuote.highlight_id.is_not(None))))


def export_rows(db: Session, project_id: uuid.UUID) -> list[dict]:
    """The project's reports for the workspace export (app/export.py): text, findings and quotes in order."""
    out = []
    for r in db.scalars(select(Report).where(Report.project_id == project_id).order_by(Report.created_at)):
        findings = db.scalars(select(ReportFinding).where(ReportFinding.report_id == r.id)
                              .order_by(ReportFinding.position)).all()
        quotes = db.scalars(select(ReportQuote).where(ReportQuote.report_id == r.id)
                            .order_by(ReportQuote.position, ReportQuote.created_at)).all()
        out.append({
            "id": r.id, "title": r.title, **{s: getattr(r, s) for s in SECTIONS},
            "created_at": r.created_at, "updated_at": r.updated_at, "published_at": r.published_at,
            "findings": [{"id": f.id, "title": f.title, "body": f.body} for f in findings],
            "quotes": [{"finding_id": q.finding_id, "highlight_id": q.highlight_id, "stance": q.stance,
                        "quote": q.quote, "transcript_title": q.transcript_title, "participant": q.participant,
                        "interview_date": q.interview_date} for q in quotes],
        })
    return out


def highlight_attribution(db: Session, h: Highlight) -> str:
    """'Mina Park, Onboarding call, 3 Dec 2026' for a highlight, as a report quote shows it. Transcript names are read
    once per transcript per request (kept in the session), so a page of highlights costs one query per interview."""
    if h.transcript_id is None:
        return "Not linked to an interview"
    seen = db.info.setdefault("report_attribution", {})
    if h.transcript_id not in seen:
        row = db.execute(select(Transcript.title, Transcript.participant, Transcript.interview_date)
                         .where(Transcript.id == h.transcript_id)).first()
        seen[h.transcript_id] = ", ".join(p for p in (row.participant, row.title, _day(row.interview_date)) if p) \
            if row else "Not linked to an interview"
    return seen[h.transcript_id]

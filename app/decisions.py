"""Decision notes: what a team decided, when and by whom, and the evidence behind it.

A decision note has a title (the decision in one line), the research question it answers, what was decided, why,
a status, and when and by whom it was decided. Its evidence is highlights from the same project, each for the
decision ("supports") or against it ("contradicts"), and it can rest on reports or single findings of reports in the
project. Interviews and participants are worked out from the evidence, never typed, and counted with app/spread.py
("6 highlights · 4 interviews · 3 participants"), the same as reports and every other place that counts evidence.

Evidence is copied in when it is added, like a report quote: once its highlight is deleted, the note keeps the copy,
marks it as removed from the project and leaves it out of the counts. A linked report or finding that is deleted
stays listed under its old title, marked as deleted.

Plans (app/billing): basic notes are on every plan. The "decision_tracking" feature (Team and Business) adds an owner
who follows the decision up, the Implemented status, and a check for new highlights that match the decision's evidence
(same tags, added since the decision was made or last checked). When a plan no longer includes it, what was set
stays and is shown; only setting it again is refused. Self-hosted installs have everything.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import auth, spread
from app.models import (Decision, DecisionEvent, DecisionEvidence, DecisionLink, Highlight, HighlightTag, Project,
                        Report, ReportFinding, Transcript, User, WorkspaceMember)
from app.recording import play_link
from app.reports import STANCES, QuoteView, Source, citation_link

TITLE_MAX = 300
TEXT_MAX = 20_000
NAME_MAX = 200
MAX_EVIDENCE = 400
MAX_LINKS = 40
NEW_SHOWN = 20
FEATURE = "decision_tracking"

STATUSES = ("proposed", "decided", "implemented", "revisited")
STATUS_LABELS = {"proposed": "Proposed", "decided": "Decided", "implemented": "Implemented", "revisited": "Revisited"}
STATUS_HINTS = {
    "proposed": "Suggested, not agreed yet.",
    "decided": "Agreed. Say when and who made the call.",
    "implemented": "Done: shipped, changed or put in place.",
    "revisited": "Opened again, because the evidence or the situation changed.",
}
TRACKED_ONLY = frozenset({"implemented"})


class DecisionError(ValueError):
    """Something a person asked for that can't be done; the message says why in plain words."""


def _clean(text: str | None, most: int = TEXT_MAX) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > most:
        raise DecisionError(f"That is longer than {most:,} characters.")
    return text


def _title(text: str | None) -> str:
    text = " ".join((text or "").split())
    if not text:
        raise DecisionError("Write the decision as its title.")
    if len(text) > TITLE_MAX:
        raise DecisionError(f"Keep the title under {TITLE_MAX:,} characters.")
    return text


def _name(text: str | None) -> str | None:
    text = " ".join((text or "").split())
    if len(text) > NAME_MAX:
        raise DecisionError(f"Keep “Decided by” under {NAME_MAX} characters.")
    return text or None


def _touch(d: Decision) -> None:
    d.updated_at = func.now()


def _event(db: Session, d: Decision, kind: str, user: User | None, status: str | None = None,
           detail: str | None = None) -> None:
    db.add(DecisionEvent(decision_id=d.id, kind=kind, status=status, detail=detail,
                         actor_id=user.id if user else None, actor_name=user.display_name if user else None))


def parse_day(raw: str | None) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise DecisionError("Give the date as year-month-day, for example 2026-12-17.")


# --- reading ------------------------------------------------------------------------------------

def list_for(db: Session, project_id: uuid.UUID) -> list[tuple[Decision, int, int]]:
    """(decision, evidence for, evidence against) for a project's decisions, the most recently changed first."""
    ev = (select(DecisionEvidence.decision_id,
                 func.count().filter(DecisionEvidence.stance == "supports").label("f"),
                 func.count().filter(DecisionEvidence.stance == "contradicts").label("a"))
          .where(DecisionEvidence.highlight_id.is_not(None))
          .group_by(DecisionEvidence.decision_id).subquery())
    rows = db.execute(select(Decision, func.coalesce(ev.c.f, 0), func.coalesce(ev.c.a, 0))
                      .outerjoin(ev, ev.c.decision_id == Decision.id)
                      .where(Decision.project_id == project_id)
                      .order_by(Decision.updated_at.desc(), Decision.id)).all()
    return [(d, int(f), int(a)) for d, f, a in rows]


def get(db: Session, project_id: uuid.UUID, decision_id: uuid.UUID) -> Decision | None:
    d = db.get(Decision, decision_id)
    return d if d is not None and d.project_id == project_id else None


@dataclass
class LinkView:
    link: DecisionLink
    href: str | None          # None: the report (or the finding) was deleted
    removed: bool

    @property
    def label(self) -> str:
        if self.link.finding_title:
            return f"{self.link.report_title}: {self.link.finding_title}"
        return self.link.report_title


@dataclass
class EventView:
    e: DecisionEvent
    text: str


@dataclass
class DecisionView:
    decision: Decision
    supports: list[QuoteView]
    contradicts: list[QuoteView]
    support_spread: spread.Spread
    against_spread: spread.Spread
    total: spread.Spread
    sources: list[Source]
    links: list[LinkView]
    history: list[EventView]
    removed: int                      # evidence whose highlight was deleted
    owner: User | None = None
    new_evidence: list[Highlight] = field(default_factory=list)
    new_total: int = 0
    checks_tags: bool = False         # some evidence has tags, so new highlights can be matched

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.decision.status, self.decision.status)


def _source_day(d: date | None) -> str:
    return f"{d.day} {d:%b %Y}" if d else ""


def _history_text(e: DecisionEvent) -> str:
    who = e.actor_name or "Someone who has left"
    if e.kind == "created":
        return f"{who} wrote it up as {STATUS_LABELS.get(e.status or '', 'proposed').lower()}"
    if e.kind == "status":
        return f"{who} marked it {STATUS_LABELS.get(e.status or '', e.status or '').lower()}"
    if e.kind == "owner":
        return f"{who} made {e.detail} the owner" if e.detail else f"{who} removed the owner"
    return who


def view(db: Session, project: Project, d: Decision, tracking: bool = False) -> DecisionView:
    rows = db.scalars(select(DecisionEvidence).where(DecisionEvidence.decision_id == d.id)
                      .order_by(DecisionEvidence.position, DecisionEvidence.created_at)).all()
    hids = [r.highlight_id for r in rows if r.highlight_id]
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

    supports, against = [], []
    for r in sorted(rows, key=lambda r: r.stance != "supports"):  # evidence for first, so sources read in order
        h = hl.get(r.highlight_id) if r.highlight_id else None
        if h is None:
            src = (source_for(("gone", r.transcript_title, r.participant), r.transcript_title, r.participant,
                              r.interview_date, None) if r.transcript_title else None)
            qv = QuoteView(r, r.quote, True, src)
        else:
            t = tr.get(h.transcript_id) if h.transcript_id else None
            src = source_for(t.id, t.title, t.participant, t.interview_date, t.id) if t else None
            pl = play_link(t.recording_url, h.start_ms) if t else None
            qv = QuoteView(r, h.text, False, src, h.start_ms, citation_link(project.id, h), pl.href if pl else None)
        (against if r.stance == "contradicts" else supports).append(qv)

    links = []
    for ln in db.scalars(select(DecisionLink).where(DecisionLink.decision_id == d.id)
                         .order_by(DecisionLink.created_at, DecisionLink.id)):
        gone = ln.report_id is None or (ln.finding_title is not None and ln.finding_id is None)
        href = None
        if ln.report_id is not None:
            href = f"/p/{project.id}/r/{ln.report_id}" + (f"#f-{ln.finding_id}" if ln.finding_id else "")
        links.append(LinkView(ln, None if gone else href, gone))

    history = [EventView(e, _history_text(e)) for e in db.scalars(
        select(DecisionEvent).where(DecisionEvent.decision_id == d.id)
        .order_by(DecisionEvent.created_at.desc(), DecisionEvent.id))]

    dv = DecisionView(
        d, supports, against,
        spread.of_highlights(db, project.id, [q.q.highlight_id for q in supports if not q.removed]),
        spread.of_highlights(db, project.id, [q.q.highlight_id for q in against if not q.removed]),
        spread.of_highlights(db, project.id, list(hl)),
        list(sources.values()), links, history, sum(1 for r in rows if r.highlight_id not in hl),
        owner=db.get(User, d.owner_id) if d.owner_id else None)
    if tracking:
        dv.checks_tags, dv.new_total, dv.new_evidence = _new_evidence(db, project.id, d, list(hl))
    return dv


def _since(d: Decision) -> datetime:
    """New evidence is what was highlighted after this: the last check, else the day it was decided, else when the
    note was written."""
    if d.evidence_checked_at is not None:
        return d.evidence_checked_at
    if d.decided_on is not None:
        return datetime.combine(d.decided_on, time.min, tzinfo=timezone.utc)
    return d.created_at


def _new_query(project_id: uuid.UUID, d: Decision, evidence_ids: list[uuid.UUID]):
    tags = (select(HighlightTag.tag_id).where(HighlightTag.highlight_id.in_(evidence_ids)))
    used = select(DecisionEvidence.highlight_id).where(DecisionEvidence.decision_id == d.id,
                                                       DecisionEvidence.highlight_id.is_not(None))
    return (select(Highlight).where(
        Highlight.project_id == project_id, Highlight.created_at > _since(d), Highlight.id.notin_(used),
        Highlight.id.in_(select(HighlightTag.highlight_id).where(HighlightTag.tag_id.in_(tags)))))


def _new_evidence(db: Session, project_id: uuid.UUID, d: Decision,
                  evidence_ids: list[uuid.UUID]) -> tuple[bool, int, list[Highlight]]:
    if not evidence_ids:
        return False, 0, []
    has_tags = db.scalar(select(func.count()).select_from(HighlightTag)
                         .where(HighlightTag.highlight_id.in_(evidence_ids))) or 0
    if not has_tags:
        return False, 0, []
    q = _new_query(project_id, d, evidence_ids)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    shown = db.scalars(q.order_by(Highlight.created_at.desc(), Highlight.id).limit(NEW_SHOWN)).all() if total else []
    return True, int(total), list(shown)


def new_evidence_counts(db: Session, project_id: uuid.UUID, decisions: list[Decision]) -> dict[uuid.UUID, int]:
    """How many new matching highlights each decision has, for the list page (decision tracking only)."""
    out = {}
    for d in decisions:
        ids = list(db.scalars(select(DecisionEvidence.highlight_id).where(
            DecisionEvidence.decision_id == d.id, DecisionEvidence.highlight_id.is_not(None))))
        if ids:
            q = _new_query(project_id, d, ids)
            n = db.scalar(select(func.count()).select_from(q.subquery())) or 0
            if n:
                out[d.id] = int(n)
    return out


def possible_owners(db: Session, project: Project) -> list[User]:
    """Workspace members who can see the project, so an owner can always open what they own."""
    rows = db.execute(select(User, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                      .where(WorkspaceMember.workspace_id == project.workspace_id)
                      .order_by(func.lower(func.coalesce(User.name, User.email)))).all()
    return [u for u, role in rows if auth.can_see_project(db, u, project, role)]


def citing_report(db: Session, project_id: uuid.UUID, report_id: uuid.UUID) -> list[Decision]:
    """Decisions in the project that rest on this report or one of its findings, for the report page."""
    return list(db.scalars(select(Decision).where(
        Decision.project_id == project_id,
        Decision.id.in_(select(DecisionLink.decision_id).where(DecisionLink.report_id == report_id)))
        .order_by(Decision.updated_at.desc())))


def link_choices(db: Session, project_id: uuid.UUID) -> list[tuple[str, str]]:
    """(value, label) for the "Based on a report" menu: each report, then its findings under it."""
    out = []
    for r in db.scalars(select(Report).where(Report.project_id == project_id).order_by(Report.updated_at.desc())):
        out.append((f"r:{r.id}", f"Report: {r.title}"))
        for n, f in enumerate(db.scalars(select(ReportFinding).where(ReportFinding.report_id == r.id)
                                         .order_by(ReportFinding.position, ReportFinding.created_at)), 1):
            out.append((f"f:{f.id}", f"  Finding {n}: {f.title}"))
    return out


# --- changing ----------------------------------------------------------------------------------

def create(db: Session, project: Project, user: User | None, title: str) -> Decision:
    d = Decision(project_id=project.id, title=_title(title), created_by=user.id if user else None)
    db.add(d)
    db.flush()
    _event(db, d, "created", user, status="proposed")
    return d


def save(db: Session, d: Decision, *, title: str, question: str, outcome: str, rationale: str,
         decided_on: str, decided_by: str) -> None:
    d.title = _title(title)
    d.question, d.outcome, d.rationale = _clean(question), _clean(outcome), _clean(rationale)
    d.decided_on = parse_day(decided_on)
    d.decided_by = _name(decided_by)
    _touch(d)


def set_status(db: Session, d: Decision, status: str, user: User | None, tracking: bool) -> None:
    if status not in STATUSES:
        raise DecisionError("That isn't a status a decision can have.")
    if status in TRACKED_ONLY and not tracking:
        raise DecisionError("The Implemented status is part of decision tracking, which this plan doesn't include.")
    if status == d.status:
        return
    d.status = status
    if status == "decided":
        if d.decided_on is None:
            d.decided_on = date.today()
        if not d.decided_by and user is not None:
            d.decided_by = user.display_name[:NAME_MAX]
    _event(db, d, "status", user, status=status)
    _touch(d)


def set_owner(db: Session, project: Project, d: Decision, owner_id: uuid.UUID | None, user: User | None) -> None:
    if owner_id == d.owner_id:
        return
    owner = None
    if owner_id is not None:
        owner = next((u for u in possible_owners(db, project) if u.id == owner_id), None)
        if owner is None:
            raise DecisionError("The owner has to be someone in the workspace who can see this project.")
    d.owner_id = owner.id if owner else None
    _event(db, d, "owner", user, detail=owner.display_name if owner else None)
    _touch(d)


def add_evidence(db: Session, d: Decision, project_id: uuid.UUID, highlight_ids: list[uuid.UUID],
                 stance: str) -> tuple[int, int]:
    """Add highlights of this project as evidence. Returns (added, already there). A highlight already in the note
    on the other side is left where it is (counted as already there). Ids from other projects are ignored."""
    if stance not in STANCES:
        stance = "supports"
    wanted = list(dict.fromkeys(highlight_ids))
    rows = db.execute(select(Highlight, Transcript.title, Transcript.participant, Transcript.interview_date)
                      .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
                      .where(Highlight.project_id == project_id, Highlight.id.in_(wanted))).all() if wanted else []
    found = {h.id: (h, t, p, day) for h, t, p, day in rows}
    here = set(db.scalars(select(DecisionEvidence.highlight_id).where(
        DecisionEvidence.decision_id == d.id, DecisionEvidence.highlight_id.in_(list(found))))) if found else set()
    new = [i for i in wanted if i in found and i not in here]
    total = db.scalar(select(func.count()).select_from(DecisionEvidence)
                      .where(DecisionEvidence.decision_id == d.id)) or 0
    if total + len(new) > MAX_EVIDENCE:
        raise DecisionError(f"A decision can have up to {MAX_EVIDENCE} pieces of evidence; this one has {total}.")
    top = db.scalar(select(func.max(DecisionEvidence.position)).where(DecisionEvidence.decision_id == d.id)) or 0
    for k, i in enumerate(new, 1):
        h, title, participant, day = found[i]
        db.add(DecisionEvidence(decision_id=d.id, highlight_id=h.id, stance=stance, position=top + k, quote=h.text,
                                transcript_title=title, participant=participant, interview_date=day))
    if new:
        _touch(d)
    return len(new), len([i for i in wanted if i in here])


def _evidence(db: Session, d: Decision, evidence_id: uuid.UUID) -> DecisionEvidence:
    e = db.get(DecisionEvidence, evidence_id)
    if e is None or e.decision_id != d.id:
        raise LookupError("evidence")
    return e


def remove_evidence(db: Session, d: Decision, evidence_id: uuid.UUID) -> None:
    db.delete(_evidence(db, d, evidence_id))
    _touch(d)


def set_stance(db: Session, d: Decision, evidence_id: uuid.UUID, stance: str) -> None:
    if stance not in STANCES:
        raise DecisionError("Evidence is either for the decision or against it.")
    _evidence(db, d, evidence_id).stance = stance
    _touch(d)


def mark_checked(d: Decision) -> None:
    """Someone went through the new matching highlights: offer only ones added after now."""
    d.evidence_checked_at = func.now()


def add_link(db: Session, project_id: uuid.UUID, d: Decision, raw: str) -> DecisionLink:
    kind, _, rid = (raw or "").partition(":")
    try:
        obj_id = uuid.UUID(rid)
    except ValueError:
        raise DecisionError("Pick a report or a finding.")
    if kind == "r":
        r = db.get(Report, obj_id)
        f = None
    elif kind == "f":
        f = db.get(ReportFinding, obj_id)
        r = db.get(Report, f.report_id) if f else None
    else:
        raise DecisionError("Pick a report or a finding.")
    if r is None or r.project_id != project_id:
        raise DecisionError("That report isn't in this project.")
    q = select(DecisionLink).where(DecisionLink.decision_id == d.id, DecisionLink.report_id == r.id)
    q = q.where(DecisionLink.finding_id == f.id) if f else q.where(DecisionLink.finding_title.is_(None))
    if db.scalar(q) is not None:
        raise DecisionError("It's already linked.")
    n = db.scalar(select(func.count()).select_from(DecisionLink).where(DecisionLink.decision_id == d.id)) or 0
    if n >= MAX_LINKS:
        raise DecisionError(f"A decision can link up to {MAX_LINKS} reports and findings.")
    ln = DecisionLink(decision_id=d.id, report_id=r.id, finding_id=f.id if f else None, report_title=r.title,
                      finding_title=f.title if f else None)
    db.add(ln)
    _touch(d)
    return ln


def remove_link(db: Session, d: Decision, link_id: uuid.UUID) -> None:
    ln = db.get(DecisionLink, link_id)
    if ln is None or ln.decision_id != d.id:
        raise LookupError("link")
    db.delete(ln)
    _touch(d)


def delete(db: Session, d: Decision) -> None:
    db.delete(d)


def export_rows(db: Session, project_id: uuid.UUID) -> list[dict]:
    """The project's decisions for the workspace export (app/export.py): text, status, evidence, links and history."""
    out = []
    for d in db.scalars(select(Decision).where(Decision.project_id == project_id).order_by(Decision.created_at)):
        owner = db.get(User, d.owner_id) if d.owner_id else None
        ev = db.scalars(select(DecisionEvidence).where(DecisionEvidence.decision_id == d.id)
                        .order_by(DecisionEvidence.position, DecisionEvidence.created_at)).all()
        links = db.scalars(select(DecisionLink).where(DecisionLink.decision_id == d.id)
                           .order_by(DecisionLink.created_at)).all()
        events = db.scalars(select(DecisionEvent).where(DecisionEvent.decision_id == d.id)
                            .order_by(DecisionEvent.created_at, DecisionEvent.id)).all()
        out.append({
            "id": d.id, "title": d.title, "question": d.question, "outcome": d.outcome, "rationale": d.rationale,
            "status": d.status, "decided_on": d.decided_on, "decided_by": d.decided_by,
            "owner": owner.email if owner else None, "created_at": d.created_at, "updated_at": d.updated_at,
            "evidence": [{"highlight_id": e.highlight_id, "stance": e.stance, "quote": e.quote,
                          "transcript_title": e.transcript_title, "participant": e.participant,
                          "interview_date": e.interview_date, "removed": e.highlight_id is None} for e in ev],
            "based_on": [{"report_id": ln.report_id, "finding_id": ln.finding_id, "report_title": ln.report_title,
                          "finding_title": ln.finding_title,
                          "removed": ln.report_id is None or (ln.finding_title is not None and ln.finding_id is None)}
                         for ln in links],
            "history": [{"kind": e.kind, "status": e.status, "detail": e.detail, "by": e.actor_name,
                         "at": e.created_at} for e in events],
        })
    return out

"""How widely a finding is spread: highlights, the interviews they come from, and the participants behind them.

A tag with 17 highlights can mean 17 people said it, or one talkative person said it 17 times. Showing
"17 highlights · 8 interviews · 6 participants" side by side keeps one vocal participant from making a small issue
look widespread. Every place that counts evidence (tag lists, filtered highlights, search, AI themes and answers,
and later reports, collections and cross-project views) should count it here so the numbers agree.

Who counts as a participant:
- Each interview's `transcripts.participant` names its participant. Names are compared ignoring case and repeated
  spaces, so "Mina Park" in two interviews of a project, or in two projects, is one person.
- An interview with no participant name counts as one participant of its own (one interview, one person). Those
  are reported in `unnamed`, so the page can say the count assumes they are different people.
- A highlight that isn't linked to an interview (some Dovetail CSV quotes) counts as a highlight only, and is
  reported in `unlinked`.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import Select, String, cast, distinct, func, literal, select
from sqlalchemy.orm import Session

from app.models import Highlight, HighlightTag, Tag, Transcript


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


@dataclass(frozen=True)
class Spread:
    highlights: int = 0
    interviews: int = 0
    participants: int = 0
    unnamed: int = 0      # interviews with no participant name, each counted as one participant
    unlinked: int = 0     # highlights not linked to any interview

    @property
    def label(self) -> str:
        """'17 highlights · 8 interviews · 6 participants'."""
        return " · ".join((_n(self.highlights, "highlight"), _n(self.interviews, "interview"),
                           _n(self.participants, "participant")))

    @property
    def people(self) -> str:
        """'8 interviews · 6 participants', for places that already show the highlight count."""
        return " · ".join((_n(self.interviews, "interview"), _n(self.participants, "participant")))

    @property
    def note(self) -> str:
        """What the counts assume, in plain words; empty when there is nothing to explain."""
        out = []
        if self.unnamed:
            out.append(f"{_n(self.unnamed, 'interview has', 'interviews have')} no participant name, so "
                       f"{'it counts' if self.unnamed == 1 else 'each counts'} as a different person.")
        if self.unlinked:
            out.append(f"{_n(self.unlinked, 'highlight isn’t', 'highlights aren’t')} linked to an interview.")
        return " ".join(out)


def participant_key(transcript_id: uuid.UUID | str | None, participant: str | None) -> str | None:
    """The identity one interview's participant is counted under (mirrors `_PKEY` in SQL)."""
    if transcript_id is None:
        return None
    name = " ".join((participant or "").split()).lower()
    return f"name:{name}" if name else f"interview:{transcript_id}"


def from_interviews(interviews: Iterable[tuple[uuid.UUID | str | None, str | None]], highlights: int = 0,
                    unlinked: int = 0) -> Spread:
    """Spread of (transcript_id, participant) pairs already in hand, such as search groups or AI citations."""
    seen: dict[str, str | None] = {}
    for tid, participant in interviews:
        if tid is not None:
            seen[str(tid)] = participant
    keys = {participant_key(tid, p) for tid, p in seen.items()}
    unnamed = sum(1 for p in seen.values() if not " ".join((p or "").split()))
    return Spread(highlights, len(seen), len(keys), unnamed, unlinked)


# The same identity as participant_key, in SQL, for counting many highlights at once.
_NAME = func.lower(func.regexp_replace(func.btrim(Transcript.participant), r"\s+", " ", "g"))
_NAMED = func.coalesce(func.btrim(Transcript.participant), "") != ""
_PKEY = func.coalesce(literal("name:") + func.nullif(_NAME, ""),
                      literal("interview:") + cast(Transcript.id, String))
_COLUMNS = (func.count(distinct(Highlight.id)),
            func.count(distinct(Highlight.transcript_id)),
            func.count(distinct(_PKEY)),
            func.count(distinct(Highlight.transcript_id)).filter(~_NAMED),
            func.count(distinct(Highlight.id)).filter(Highlight.transcript_id.is_(None)))


def _row(row) -> Spread:
    return Spread(*(int(v or 0) for v in row)) if row is not None else Spread()


def by_tag(db: Session, workspace_id: uuid.UUID, project_id: uuid.UUID | None = None,
           hidden: Sequence[uuid.UUID] = ()) -> dict[uuid.UUID, Spread]:
    """Spread per tag. Like services.tag_counts: ``project_id`` counts one project's highlights only; ``hidden``
    projects (private ones the reader may not see) are left out."""
    q = (select(HighlightTag.tag_id, *_COLUMNS)
         .join(Highlight, Highlight.id == HighlightTag.highlight_id)
         .join(Tag, Tag.id == HighlightTag.tag_id)
         .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
         .where(Tag.workspace_id == workspace_id))
    if hidden:
        q = q.where(Highlight.project_id.notin_(list(hidden)))
    if project_id is not None:
        q = q.where(Highlight.project_id == project_id)
    return {r[0]: _row(r[1:]) for r in db.execute(q.group_by(HighlightTag.tag_id)).all()}


def of_query(db: Session, highlights: Select) -> Spread:
    """Spread of the highlights a page lists: ``highlights`` is its select(Highlight) with filters, before paging."""
    ids = highlights.with_only_columns(Highlight.id).order_by(None)
    q = (select(*_COLUMNS).select_from(Highlight)
         .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
         .where(Highlight.id.in_(ids)))
    return _row(db.execute(q).one_or_none())


def of_highlights(db: Session, project_id: uuid.UUID, highlight_ids: Iterable[uuid.UUID | str]) -> Spread:
    """Spread of chosen highlights in one project (an AI theme's quotes). Ids from elsewhere are ignored."""
    ids = []
    for h in highlight_ids:
        try:
            ids.append(uuid.UUID(str(h)))
        except ValueError:
            continue
    if not ids:
        return Spread()
    q = (select(*_COLUMNS).select_from(Highlight)
         .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
         .where(Highlight.project_id == project_id, Highlight.id.in_(ids)))
    return _row(db.execute(q).one_or_none())


def of_transcripts(db: Session, project_id: uuid.UUID, transcript_ids: Iterable[uuid.UUID | str]) -> Spread:
    """Interviews and participants behind quotes taken straight from transcripts (an AI answer's citations).
    Uses today's participant names, so a renamed participant is counted under the new name."""
    ids = []
    for t in transcript_ids:
        try:
            ids.append(uuid.UUID(str(t)))
        except (ValueError, TypeError):
            continue
    if not ids:
        return Spread()
    rows = db.execute(select(Transcript.id, Transcript.participant)
                      .where(Transcript.project_id == project_id, Transcript.id.in_(ids))).all()
    return from_interviews(rows)

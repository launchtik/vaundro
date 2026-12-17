"""Search results for the web pages, grouped by interview.

`services.search` stays the flat list the API and MCP return. This module answers the same query for the search
page: each matching interview once, with the passages, highlights and notes that matched inside it, in reading
order. A transcript passage that a matching highlight already covers is left out, so a quote shows once.

Matching is the same Postgres `english` text search as `services.search` (word forms, common words ignored); see
docs/feature-inventory.md "Search".
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from markupsafe import Markup, escape
from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from app.models import Highlight, Project, Tag, Transcript
from app.services import natural_key
from app.spread import Spread, from_interviews

MAX_INTERVIEWS = 100       # transcripts looked at, best first
MAX_HIGHLIGHTS = 500
SHOWN_PER_GROUP = 8        # the rest of a group's matches sit behind "Show N more"
KEPT_PER_GROUP = 40        # beyond this a group only counts its matches
_LONG_LINE = 700           # transcripts without timed segments are split into lines; longer lines into sentences


@dataclass
class Match:
    where: str                     # "transcript" | "highlight" | "note" | "name" (title or participant)
    snippet: Markup
    href: str | None
    start_ms: int | None = None
    offset: int | None = None      # position in the transcript, for reading order
    tags: list[Tag] = field(default_factory=list)
    note: Markup | None = None     # the highlight's research note (marked when it matched)
    rank: float = 0.0


@dataclass
class Group:
    project_id: uuid.UUID
    transcript_id: uuid.UUID | None
    title: str
    participant: str | None
    interview_date: date | None
    matches: list[Match] = field(default_factory=list)
    rank: float = 0.0
    total: int = 0                 # matches found, including any past KEPT_PER_GROUP

    @property
    def not_listed(self) -> int:
        return self.total - len(self.matches)

    @property
    def heading(self) -> str:
        return self.participant or self.title

    @property
    def shown(self) -> list[Match]:
        return self.matches[:SHOWN_PER_GROUP]

    @property
    def hidden(self) -> list[Match]:
        return self.matches[SHOWN_PER_GROUP:]


@dataclass
class Results:
    groups: list[Group]
    common_words_only: bool = False   # every word was one search ignores ("not", "the" ...)
    capped: bool = False              # more interviews matched than were looked at

    @property
    def match_count(self) -> int:
        return sum(g.total for g in self.groups)

    @property
    def interview_count(self) -> int:
        return sum(1 for g in self.groups if g.transcript_id)

    @property
    def unlinked_count(self) -> int:
        return sum(g.total for g in self.groups if not g.transcript_id)

    @property
    def spread(self) -> Spread:
        """Interviews and participants the matches come from (app/spread.py), so many matches from one talkative
        participant read as one person."""
        return from_interviews(((g.transcript_id, g.participant) for g in self.groups),
                               unlinked=self.unlinked_count)

    @property
    def participant_count(self) -> int:
        return self.spread.participants


def _marked(s: str | None) -> Markup:
    """ts_headline output -> escaped text with <mark> kept."""
    s = str(escape(s or ""))
    return Markup(s.replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>"))


def passages(t: Transcript) -> list[tuple[int, int, int | None]]:
    """(start, end, start_ms) pieces of a transcript to match one by one: its timed segments when it has them,
    otherwise its lines, with very long lines split after sentences."""
    body = t.body
    if t.segments:
        out = []
        for seg in t.segments:
            o, n = seg.get("offset"), seg.get("length")
            if o is None or n is None:
                continue
            out.append((o, o + n, seg.get("start_ms")))
        if out:
            return out
    out = []
    for m in re.finditer(r"[^\n]+", body):
        s, e = m.span()
        if e - s <= _LONG_LINE:
            out.append((s, e, None))
            continue
        cut = s
        for sm in re.finditer(r"(?<=[.!?])\s+", body[s:e]):
            if s + sm.start() - cut >= 200:
                out.append((cut, s + sm.start(), None))
                cut = s + sm.end()
        out.append((cut, e, None))
    return [(s, e, ms) for s, e, ms in out if body[s:e].strip()]


def search(db: Session, q: str, *, project_id: uuid.UUID | None = None, workspace_id: uuid.UUID | None = None,
           tag_id: uuid.UUID | None = None, hidden: Sequence[uuid.UUID] = ()) -> Results:
    """``hidden``: projects left out (private ones the reader may not see; auth.hidden_project_ids)."""
    if (project_id is None) == (workspace_id is None):
        raise ValueError("pass exactly one of project_id or workspace_id")
    q = q.strip()[:200]
    if not q:
        return Results([])
    if db.execute(text("SELECT numnode(websearch_to_tsquery('english', :q)) = 0"), {"q": q}).scalar():
        return Results([], common_words_only=True)
    scope = project_id or workspace_id
    tsq = "websearch_to_tsquery('english', :q)"

    # Highlights: which part matched (the quote, the note, or only both together), with marks.
    hl_rows = db.execute(text(f"""
        SELECT h.id,
               to_tsvector('english', h.text) @@ {tsq} AS in_text,
               to_tsvector('english', coalesce(h.note, '')) @@ {tsq} AS in_note,
               ts_headline('english', h.text, {tsq}, 'HighlightAll=true,StartSel=<mark>,StopSel=</mark>') AS text_hl,
               ts_headline('english', coalesce(h.note, ''), {tsq}, 'HighlightAll=true,StartSel=<mark>,StopSel=</mark>') AS note_hl,
               ts_rank(h.search, {tsq}) * 1.2 AS rank
          FROM highlights h JOIN projects p ON p.id = h.project_id
         WHERE p.{'id' if project_id else 'workspace_id'} = :scope AND p.id <> ALL(CAST(:hidden AS uuid[])) AND h.search @@ {tsq}
           AND (CAST(:tag_id AS uuid) IS NULL OR EXISTS (
                SELECT 1 FROM highlight_tags ht WHERE ht.highlight_id = h.id AND ht.tag_id = CAST(:tag_id AS uuid)))
         ORDER BY rank DESC LIMIT :lim
    """), {"q": q, "scope": scope, "tag_id": tag_id, "lim": MAX_HIGHLIGHTS, "hidden": list(hidden)}).mappings().all()
    hl_info = {r["id"]: r for r in hl_rows}
    hls = db.scalars(select(Highlight).where(Highlight.id.in_(list(hl_info)))
                     .options(selectinload(Highlight.tags))).all() if hl_info else []

    # Transcripts: skipped when filtering by tag (a tag belongs to highlights only).
    ts_rows = [] if tag_id else db.execute(text(f"""
        SELECT t.id, ts_rank(t.search, {tsq}) AS rank, to_tsvector('english', t.body) @@ {tsq} AS in_body
          FROM transcripts t JOIN projects p ON p.id = t.project_id
         WHERE p.{'id' if project_id else 'workspace_id'} = :scope AND p.id <> ALL(CAST(:hidden AS uuid[])) AND t.search @@ {tsq}
         ORDER BY rank DESC LIMIT :lim
    """), {"q": q, "scope": scope, "lim": MAX_INTERVIEWS + 1, "hidden": list(hidden)}).mappings().all()
    capped = len(ts_rows) > MAX_INTERVIEWS
    ts_rows = ts_rows[:MAX_INTERVIEWS]
    ts_info = {r["id"]: r for r in ts_rows}
    t_ids = set(ts_info) | {h.transcript_id for h in hls if h.transcript_id}
    transcripts = {t.id: t for t in db.scalars(select(Transcript).where(Transcript.id.in_(list(t_ids))))} if t_ids else {}

    groups: dict[object, Group] = {}

    def group_for(project_id_: uuid.UUID, t: Transcript | None) -> Group:
        key = t.id if t else ("unlinked", project_id_)
        if key not in groups:
            groups[key] = (Group(project_id_, t.id, t.title, t.participant, t.interview_date) if t
                           else Group(project_id_, None, "Imported quotes with no transcript", None, None))
        return groups[key]

    covered: dict[uuid.UUID, list[tuple[int, int]]] = {}
    for h in hls:
        r = hl_info[h.id]
        t = transcripts.get(h.transcript_id) if h.transcript_id else None
        where = "highlight" if r["in_text"] or not r["in_note"] else "note"
        href = (f"/p/{h.project_id}/t/{h.transcript_id}#h-{h.id}" if h.transcript_id
                else f"/p/{h.project_id}/highlights#h-{h.id}")
        note = _marked(r["note_hl"]) if h.note else None
        g = group_for(h.project_id, t)
        g.matches.append(Match(where, _marked(r["text_hl"]) if r["in_text"] else Markup(escape(h.text)), href,
                               h.start_ms, h.start_offset, sorted(h.tags, key=lambda x: natural_key(x.name)), note,
                               r["rank"]))
        g.rank = max(g.rank, r["rank"])
        if h.transcript_id and h.start_offset is not None:
            covered.setdefault(h.transcript_id, []).append((h.start_offset, h.end_offset))

    # Passages: one query matches every piece of every matching transcript.
    pieces: list[tuple[uuid.UUID, int, int, int | None]] = []
    for tid in ts_info:
        t = transcripts[tid]
        for s, e, ms in passages(t):
            pieces.append((tid, s, e, ms))
    hits: dict[int, str] = {}
    if pieces:
        rows = db.execute(text(f"""
            SELECT u.i, ts_headline('english', u.txt, {tsq},
                        'MaxFragments=2,MinWords=8,MaxWords=30,FragmentDelimiter= … ,StartSel=<mark>,StopSel=</mark>')
              FROM unnest(CAST(:txts AS text[])) WITH ORDINALITY AS u(txt, i)
             WHERE to_tsvector('english', u.txt) @@ {tsq}
        """), {"q": q, "txts": [transcripts[tid].body[s:e] for tid, s, e, _ in pieces]}).all()
        hits = {int(i) - 1: hl for i, hl in rows}
    found_in: set[uuid.UUID] = set()
    for i, hl in sorted(hits.items()):
        tid, s, e, ms = pieces[i]
        found_in.add(tid)
        if any(a < e and s < b for a, b in covered.get(tid, [])):
            continue                     # a matching highlight already shows this passage
        t = transcripts[tid]
        g = group_for(t.project_id, t)
        g.matches.append(Match("transcript", _marked(hl), f"/p/{t.project_id}/t/{tid}?at={s}-{e}#found",
                               ms, s, rank=ts_info[tid]["rank"]))
    for tid, r in ts_info.items():
        t = transcripts[tid]
        g = group_for(t.project_id, t)
        g.rank = max(g.rank, r["rank"])
        if tid in found_in or g.matches:
            continue
        if r["in_body"]:
            # The words are in the transcript but no single line holds them all (a phrase across lines).
            snip = db.execute(text(f"""SELECT ts_headline('english', :b, {tsq},
                'MaxFragments=2,MinWords=8,MaxWords=30,FragmentDelimiter= … ,StartSel=<mark>,StopSel=</mark>')"""),
                {"b": t.body, "q": q}).scalar()
            g.matches.append(Match("transcript", _marked(snip), f"/p/{t.project_id}/t/{tid}", rank=r["rank"]))
        else:
            g.matches.append(Match("name", Markup(escape(t.title)), f"/p/{t.project_id}/t/{tid}", rank=r["rank"]))

    for g in groups.values():
        g.matches.sort(key=lambda m: (m.offset is None, m.offset or 0))
        g.total = len(g.matches)
        del g.matches[KEPT_PER_GROUP:]
    ordered = sorted(groups.values(), key=lambda g: (g.transcript_id is None, -g.rank))
    interviews = [g for g in ordered if g.transcript_id]
    if len(interviews) > MAX_INTERVIEWS:
        capped = True
        keep = {id(g) for g in interviews[:MAX_INTERVIEWS]}
        ordered = [g for g in ordered if not g.transcript_id or id(g) in keep]
    return Results(ordered, capped=capped)

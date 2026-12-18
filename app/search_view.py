"""Search results for the web pages, grouped by interview, by project or by tag, with filters.

`services.search` stays the flat list the API and MCP return. This module answers the same query for the search
page: each matching interview once, with the passages, highlights and notes that matched inside it, in reading
order. A transcript passage that a matching highlight already covers is left out, so a quote shows once.

The same matches can be grouped by project or by tag instead (`group=`), each group counted as highlights ·
interviews · participants (app/spread.py). Filters (`Filters`) narrow by project, tag, participant, interview and
interview date, and say whether to look in highlights, transcripts or both. With filters and no words the page
lists the highlights the filters keep, so a saved search such as "Pricing, from enterprise interviews this
quarter" works without a search word.

Matching is the same Postgres `english` text search as `services.search` (word forms, common words ignored); see
docs/feature-inventory.md "Search". ``search_meaning`` answers the same page by meaning instead (app/meaning.py,
docs/search-by-meaning.md), with the same filters and groupings.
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
KEPT_PER_WIDE_GROUP = 80   # the same for a project or tag group, which gathers many interviews
GROUPINGS = ("interview", "project", "tag")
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
    source: "Group | None" = None  # the interview group it belongs to (shown on project and tag groups)

    @property
    def is_highlight(self) -> bool:
        return self.where in ("highlight", "note")


@dataclass
class Group:
    project_id: uuid.UUID | None
    transcript_id: uuid.UUID | None
    title: str
    participant: str | None
    interview_date: date | None
    matches: list[Match] = field(default_factory=list)
    rank: float = 0.0
    total: int = 0                 # matches found, including any past KEPT_PER_GROUP
    kind: str = "interview"        # "interview" | "project" | "tag" | "untagged" (tag grouping's last group)
    tag: Tag | None = None
    spread: Spread | None = None   # project and tag groups: highlights · interviews · participants

    @property
    def not_listed(self) -> int:
        return self.total - len(self.matches)

    @property
    def heading(self) -> str:
        if self.kind != "interview":
            return self.title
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
    highlights_capped: bool = False   # more highlights matched than were looked at
    group_by: str = "interview"
    browsing: bool = False            # no words: the highlights the filters keep
    interviews: list[Group] = field(default_factory=list)  # always the interview groups, whatever group_by is
    by: str = "words"                 # "words" | "meaning" (app/meaning.py)
    meaning: object | None = None     # meaning.Status when search by meaning was asked for or can be offered

    def __post_init__(self):
        if not self.interviews:
            self.interviews = self.groups

    @property
    def match_count(self) -> int:
        return sum(g.total for g in self.interviews)

    @property
    def interview_count(self) -> int:
        return sum(1 for g in self.interviews if g.transcript_id)

    @property
    def unlinked_count(self) -> int:
        return sum(g.total for g in self.interviews if not g.transcript_id)

    @property
    def spread(self) -> Spread:
        """Interviews and participants the matches come from (app/spread.py), so many matches from one talkative
        participant read as one person."""
        return from_interviews(((g.transcript_id, g.participant) for g in self.interviews),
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


@dataclass(frozen=True)
class Filters:
    """What the search page narrows by. Several values of one kind mean any of them (two tags: either tag);
    different kinds all apply (a tag and a participant: highlights with that tag from that participant)."""
    projects: tuple[uuid.UUID, ...] = ()
    tags: tuple[uuid.UUID, ...] = ()
    participants: tuple[str, ...] = ()       # names as app/spread.py compares them: lower case, single spaces
    interview: uuid.UUID | None = None
    date_from: date | None = None            # interview date, inclusive
    date_to: date | None = None
    only: str = ""                           # "" (both) | "highlights" | "transcripts"

    @property
    def narrows_interviews(self) -> bool:
        """Filters that only an interview can meet, so quotes with no transcript drop out."""
        return bool(self.participants or self.interview or self.date_from or self.date_to)

    @property
    def active(self) -> bool:
        return bool(self.projects or self.tags or self.only or self.narrows_interviews)

    @property
    def wants_highlights(self) -> bool:
        return self.only != "transcripts" or bool(self.tags)

    @property
    def wants_transcripts(self) -> bool:
        return self.only != "highlights" and not self.tags   # a tag belongs to highlights only


def name_key(participant: str | None) -> str:
    """A participant's name the way filters and app/spread.py compare it."""
    return " ".join((participant or "").split()).lower()


# Postgres twin of name_key: \s+ also covers the Unicode spaces str.split() splits on.
_NAME_SQL = r"lower(btrim(regexp_replace(coalesce(t.participant, ''), '\s+', ' ', 'g')))"


def _interview_conditions(f: Filters, params: dict) -> list[str]:
    """SQL on `t` (transcripts) for the filters only an interview can meet."""
    out = []
    if f.interview:
        out.append("t.id = CAST(:f_interview AS uuid)")
        params["f_interview"] = f.interview
    if f.participants:
        out.append(f"{_NAME_SQL} = ANY(CAST(:f_people AS text[]))")
        params["f_people"] = list(f.participants)
    if f.date_from:
        out.append("t.interview_date >= :f_from")
        params["f_from"] = f.date_from
    if f.date_to:
        out.append("t.interview_date <= :f_to")
        params["f_to"] = f.date_to
    return out


def search(db: Session, q: str, *, project_id: uuid.UUID | None = None, workspace_id: uuid.UUID | None = None,
           tag_id: uuid.UUID | None = None, hidden: Sequence[uuid.UUID] = (), filters: Filters | None = None,
           group_by: str = "interview", project_names: dict | None = None) -> Results:
    """``hidden``: projects left out (private ones the reader may not see; auth.hidden_project_ids).
    ``tag_id`` is the older single-tag filter, the same as ``Filters(tags=(tag_id,))``.
    ``project_names`` titles project groups ({id: name}); without it they fall back to "Project"."""
    if (project_id is None) == (workspace_id is None):
        raise ValueError("pass exactly one of project_id or workspace_id")
    f = filters or Filters()
    if tag_id and tag_id not in f.tags:
        f = Filters(**{**f.__dict__, "tags": (*f.tags, tag_id)})
    group_by = group_by if group_by in GROUPINGS else "interview"
    q = q.strip()[:200]
    browsing = not q
    if browsing and not f.active:
        return Results([], group_by=group_by)
    if browsing and not f.wants_highlights:
        return Results([], group_by=group_by, browsing=True)  # transcripts are searched by words only
    if not browsing and db.execute(text("SELECT numnode(websearch_to_tsquery('english', :q)) = 0"), {"q": q}).scalar():
        return Results([], common_words_only=True, group_by=group_by)
    scope = project_id or workspace_id
    tsq = "websearch_to_tsquery('english', :q)"
    base = {"q": q, "scope": scope, "hidden": list(hidden)}
    # t is the interview in both queries below (LEFT JOINed for highlights); archived ones are left out
    where_scope = (f"p.{'id' if project_id else 'workspace_id'} = :scope AND p.id <> ALL(CAST(:hidden AS uuid[]))"
                   " AND t.archived_at IS NULL"
                   + (" AND p.id = ANY(CAST(:f_projects AS uuid[]))" if f.projects else ""))
    if f.projects:
        base["f_projects"] = list(f.projects)

    # Highlights: which part matched (the quote, the note, or only both together), with marks.
    hl_rows = []
    if f.wants_highlights:
        params = {**base, "lim": MAX_HIGHLIGHTS + 1}
        conds = [where_scope]
        if not browsing:
            conds.append(f"h.search @@ {tsq}")
        if f.tags:
            conds.append("EXISTS (SELECT 1 FROM highlight_tags ht WHERE ht.highlight_id = h.id"
                         " AND ht.tag_id = ANY(CAST(:f_tags AS uuid[])))")
            params["f_tags"] = list(f.tags)
        conds += _interview_conditions(f, params)
        if browsing:
            cols = """h.id, true AS in_text, false AS in_note, h.text AS text_hl, coalesce(h.note, '') AS note_hl,
                      CAST(0 AS float8) AS rank"""
            order = "t.interview_date DESC NULLS LAST, h.created_at DESC"
        else:
            cols = f"""h.id,
               to_tsvector('english', h.text) @@ {tsq} AS in_text,
               to_tsvector('english', coalesce(h.note, '')) @@ {tsq} AS in_note,
               ts_headline('english', h.text, {tsq}, 'HighlightAll=true,StartSel=<mark>,StopSel=</mark>') AS text_hl,
               ts_headline('english', coalesce(h.note, ''), {tsq}, 'HighlightAll=true,StartSel=<mark>,StopSel=</mark>') AS note_hl,
               ts_rank(h.search, {tsq}) * 1.2 AS rank"""
            order = "rank DESC"
        hl_rows = db.execute(text(f"""
            SELECT {cols}
              FROM highlights h JOIN projects p ON p.id = h.project_id
                   LEFT JOIN transcripts t ON t.id = h.transcript_id
             WHERE {' AND '.join(conds)}
             ORDER BY {order} LIMIT :lim
        """), params).mappings().all()
    highlights_capped = len(hl_rows) > MAX_HIGHLIGHTS
    hl_rows = hl_rows[:MAX_HIGHLIGHTS]
    hl_info = {r["id"]: r for r in hl_rows}
    hls = db.scalars(select(Highlight).where(Highlight.id.in_(list(hl_info)))
                     .options(selectinload(Highlight.tags))).all() if hl_info else []

    # Transcripts: by words only, and skipped when filtering by tag (a tag belongs to highlights only).
    ts_rows = []
    if not browsing and f.wants_transcripts:
        params = {**base, "lim": MAX_INTERVIEWS + 1}
        conds = [where_scope, f"t.search @@ {tsq}", *_interview_conditions(f, params)]
        ts_rows = db.execute(text(f"""
            SELECT t.id, ts_rank(t.search, {tsq}) AS rank, to_tsvector('english', t.body) @@ {tsq} AS in_body
              FROM transcripts t JOIN projects p ON p.id = t.project_id
             WHERE {' AND '.join(conds)}
             ORDER BY rank DESC LIMIT :lim
        """), params).mappings().all()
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
        if browsing:
            snippet, note = Markup(escape(h.text)), (Markup(escape(h.note)) if h.note else None)
        else:
            snippet = _marked(r["text_hl"]) if r["in_text"] else Markup(escape(h.text))
            note = _marked(r["note_hl"]) if h.note else None
        g = group_for(h.project_id, t)
        g.matches.append(Match(where, snippet, href, h.start_ms, h.start_offset,
                               sorted(h.tags, key=lambda x: natural_key(x.name)), note, r["rank"]))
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

    return _finish(groups, browsing=browsing, group_by=group_by, project_names=project_names, capped=capped,
                   highlights_capped=highlights_capped)


def search_meaning(db: Session, ws, q: str, *, project_id: uuid.UUID | None = None, hidden: Sequence[uuid.UUID] = (),
                   filters: Filters | None = None, group_by: str = "interview",
                   project_names: dict | None = None) -> Results:
    """The same page, by meaning (app/meaning.py): the passages and highlights closest to what ``q`` says, whatever
    words they use. The filters work as in word search. With no words it is word search's list of highlights.
    ``Results.meaning`` says whether search by meaning can run here and how far its vectors are."""
    from app import meaning
    from app.ai.providers import AIError

    f = filters or Filters()
    group_by = group_by if group_by in GROUPINGS else "interview"
    q = q.strip()[:200]
    scope_ids = [project_id] if project_id else None
    state = meaning.status(db, ws, scope_ids)
    if not q or not state.usable:
        out = (search(db, q, project_id=project_id, workspace_id=None if project_id else ws.id, hidden=hidden,
                      filters=f, group_by=group_by, project_names=project_names)
               if not q else Results([], group_by=group_by))
        out.by, out.meaning = "meaning", state
        return out
    params: dict = {}
    conds = []
    if f.projects:
        conds.append("p.id = ANY(CAST(:f_projects AS uuid[]))")
        params["f_projects"] = list(f.projects)
    if not f.wants_highlights:
        conds.append("i.transcript_id IS NOT NULL")
    if not f.wants_transcripts:
        conds.append("i.highlight_id IS NOT NULL")
    if f.tags:
        conds.append("EXISTS (SELECT 1 FROM highlight_tags ht WHERE ht.highlight_id = h.id"
                     " AND ht.tag_id = ANY(CAST(:f_tags AS uuid[])))")
        params["f_tags"] = list(f.tags)
    conds += _interview_conditions(f, params)
    try:
        found = meaning.find(db, ws, q, project_id=project_id, hidden=hidden, conditions=conds, params=params)
    except meaning.Unavailable as e:
        return Results([], group_by=group_by, by="meaning", meaning=meaning.Status(e.state, e.message))
    except AIError as e:  # the workspace's own AI server didn't answer for the words searched
        return Results([], group_by=group_by, by="meaning",
                       meaning=meaning.Status("error", f"Couldn't search by meaning just now: {e.message}"))

    hl_ids = [h.highlight_id for h in found.hits if h.highlight_id]
    hls = {h.id: h for h in db.scalars(select(Highlight).where(Highlight.id.in_(hl_ids))
                                       .options(selectinload(Highlight.tags)))} if hl_ids else {}
    t_ids = {h.transcript_id for h in found.hits if h.transcript_id}
    transcripts = {t.id: t for t in db.scalars(select(Transcript).where(Transcript.id.in_(list(t_ids))))} if t_ids else {}

    groups: dict[object, Group] = {}

    def group_for(pid: uuid.UUID, t: Transcript | None) -> Group:
        key = t.id if t else ("unlinked", pid)
        if key not in groups:
            groups[key] = (Group(pid, t.id, t.title, t.participant, t.interview_date) if t
                           else Group(pid, None, "Imported quotes with no transcript", None, None))
        return groups[key]

    covered: dict[uuid.UUID, list[tuple[int, int]]] = {}
    for hit in found.hits:
        h = hls.get(hit.highlight_id) if hit.highlight_id else None
        if h is None:                    # a passage (next loop), or a highlight deleted a moment ago
            continue
        t = transcripts.get(h.transcript_id) if h.transcript_id else None
        href = (f"/p/{h.project_id}/t/{h.transcript_id}#h-{h.id}" if h.transcript_id
                else f"/p/{h.project_id}/highlights#h-{h.id}")
        g = group_for(h.project_id, t)
        g.matches.append(Match("highlight", Markup(escape(h.text)), href, h.start_ms, h.start_offset,
                               sorted(h.tags, key=lambda x: natural_key(x.name)),
                               Markup(escape(h.note)) if h.note else None, hit.score))
        g.rank = max(g.rank, hit.score)
        if h.transcript_id and h.start_offset is not None:
            covered.setdefault(h.transcript_id, []).append((h.start_offset, h.end_offset))
    for hit in found.hits:
        if hit.highlight_id or hit.transcript_id not in transcripts or hit.start_offset is None:
            continue
        t = transcripts[hit.transcript_id]
        s, e = hit.start_offset, hit.end_offset
        if e > len(t.body) or any(a < e and s < b for a, b in covered.get(t.id, [])):
            continue                     # a matching highlight already shows this passage
        g = group_for(t.project_id, t)
        g.matches.append(Match("transcript", _excerpt(t.body[s:e]), f"/p/{t.project_id}/t/{t.id}?at={s}-{e}#found",
                               hit.start_ms, s, rank=hit.score))
        g.rank = max(g.rank, hit.score)
    out = _finish(groups, browsing=False, group_by=group_by, project_names=project_names, by="meaning")
    out.meaning = state
    return out


def _excerpt(passage: str, limit: int = 420) -> Markup:
    """A passage found by meaning, shortened at a word end. Nothing is marked: no single word is the match."""
    passage = " ".join(passage.split())
    if len(passage) > limit:
        cut = passage.rfind(" ", 0, limit)
        passage = passage[:cut if cut > limit // 2 else limit].rstrip(",;: ") + " …"
    return Markup(escape(passage))


def _finish(groups: dict, *, browsing: bool, group_by: str, project_names: dict | None, capped: bool = False,
            highlights_capped: bool = False, by: str = "words") -> Results:
    """Order the interview groups (and the matches in each, in reading order) and regroup them by project or tag."""
    for g in groups.values():
        g.matches.sort(key=lambda m: (m.offset is None, m.offset or 0))
        for m in g.matches:
            m.source = g
        g.total = len(g.matches)
    if browsing:   # no ranks: newest interviews first, then by name
        ordered = sorted(groups.values(), key=lambda g: (g.transcript_id is None,
                                                         -(g.interview_date.toordinal() if g.interview_date else 0),
                                                         natural_key(g.heading)))
    else:
        ordered = sorted(groups.values(), key=lambda g: (g.transcript_id is None, -g.rank))
    interviews = [g for g in ordered if g.transcript_id]
    if len(interviews) > MAX_INTERVIEWS:
        capped = True
        keep = {id(g) for g in interviews[:MAX_INTERVIEWS]}
        ordered = [g for g in ordered if not g.transcript_id or id(g) in keep]

    shown = ordered
    if group_by == "project":
        shown = _by_project(ordered, project_names or {})
    elif group_by == "tag":
        shown = _by_tag(ordered)
    for g in ordered:
        del g.matches[KEPT_PER_GROUP:]
    return Results(shown, capped=capped, highlights_capped=highlights_capped, group_by=group_by,
                   browsing=browsing, interviews=ordered, by=by)



def _wide_group(kind: str, title: str, matches: list[Match], *, project_id=None, tag: Tag | None = None) -> Group:
    """A project or tag group: matches from many interviews, best interview first, reading order inside each."""
    seen: dict = {}
    for m in matches:
        if m.source is not None and m.source.transcript_id:
            seen.setdefault(m.source.transcript_id, m.source.participant)
    g = Group(project_id, None, title, None, None, kind=kind, tag=tag)
    g.matches = list(matches)
    g.total = len(matches)
    g.spread = from_interviews(seen.items(), highlights=sum(1 for m in matches if m.is_highlight),
                               unlinked=sum(1 for m in matches if m.is_highlight and not (m.source and m.source.transcript_id)))
    g.rank = max((m.source.rank for m in matches if m.source), default=0.0)
    del g.matches[KEPT_PER_WIDE_GROUP:]
    return g


def _by_project(ordered: list[Group], names: dict) -> list[Group]:
    """One group per project, projects in the order their best interview ranks."""
    per: dict[uuid.UUID, list[Match]] = {}
    for g in ordered:
        per.setdefault(g.project_id, []).extend(g.matches)
    return [_wide_group("project", names.get(pid) or "Project", ms, project_id=pid) for pid, ms in per.items()]


def _by_tag(ordered: list[Group]) -> list[Group]:
    """One group per tag: a highlight with two tags is in both. Untagged highlights and transcript passages come
    last, in one group. Tags with the most participants first, so a finding many people share leads."""
    per: dict[uuid.UUID, tuple[Tag, list[Match]]] = {}
    rest: list[Match] = []
    for g in ordered:
        for m in g.matches:
            if m.tags:
                for t in m.tags:
                    per.setdefault(t.id, (t, []))[1].append(m)
            else:
                rest.append(m)
    out = [_wide_group("tag", t.name, ms, tag=t) for t, ms in per.values()]
    out.sort(key=lambda g: (-g.spread.participants, -g.spread.highlights, natural_key(g.title)))
    if rest:
        out.append(_wide_group("untagged", "No tag", rest))
    return out

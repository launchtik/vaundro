"""Version history for reports, decision notes, interviews and tags: every saved state, who saved it and when, and a
way back.

Versions are written by the database session itself (the hooks at the bottom), so no route can forget: when a
transaction that changed a report (its text, findings or quotes) or a decision note (its text, evidence or linked
reports) commits, the item's new state is saved. One person's edits within EDIT_WINDOW share a version, so a
history reads as editing sessions, not keystrokes. Each item keeps its newest MAX_VERSIONS.

Restoring a version puts back the text and the findings, quotes, evidence and links it had, with their ids, and is
itself saved as a new version, so a restore can be undone. A quote whose highlight has been deleted since comes
back as its saved copy, like any quote of a deleted highlight. A decision's status and owner are not part of its
versions: they have their own history on the page, and a restore leaves them as they are.

Interviews (transcripts) keep their title, participant, date, recording link, text and timed lines, plus where each
highlight sat in that text. Restoring one puts the text back and moves the highlights with it: a highlight the
version knew goes back to its place then, a later one is found again by its words (only where they are there
once), and one that can't be placed keeps its quote and loses its place, as after a correction. AI citations are
placed again the same way (app/citations.py), so they never point at other words. Highlights made or deleted since
are not made or deleted by a restore. Tags keep their name, colour, description and the highlights they were on;
restoring one gives the highlights that still exist back their tag (and takes it off the ones that didn't have it),
but only in projects the person restoring can see: highlights in private projects they aren't in stay as they are.

Plans: versions are kept on every plan, so moving up shows the history from before. Seeing and restoring them is
the "version_history" feature (Team and Business; every self-hosted install). Versions go with their item into the
recycle bin and come back with it; deleting it for good deletes them.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import event, func, inspect, select, text
from sqlalchemy.orm import Session

from app import recycle_bin
from app.models import (AIResult, Decision, DecisionEvidence, DecisionLink, DecisionVersion, Highlight, Report,
                        ReportFinding, ReportQuote, ReportVersion, Tag, TagVersion, Transcript, TranscriptVersion, User)

FEATURE = "version_history"
EDIT_WINDOW = timedelta(minutes=10)
MAX_VERSIONS = 200
KEEP = {"transcript": 60}  # interviews are long: fewer versions each


@dataclass(frozen=True)
class Child:
    key: str               # name in the snapshot
    table: str
    fields: tuple[str, ...]  # what a version keeps and puts back (besides id)
    order: str
    compared: bool = True    # False: kept to help a restore, but changing it doesn't make a new version
    source: str | None = None  # SQL for the rows ("x" is the item) when they aren't simply its child table


@dataclass(frozen=True)
class Spec:
    table: str
    model: type
    version_model: type
    fk: str
    fields: tuple[str, ...]
    children: tuple[Child, ...]


SPECS = {
    "report": Spec("reports", Report, ReportVersion, "report_id",
                   ("title", "summary", "objectives", "limitations", "recommendations"),
                   (Child("findings", "report_findings", ("position", "title", "body"), "position, id"),
                    Child("quotes", "report_quotes", ("finding_id", "highlight_id", "stance", "position", "quote",
                                                      "transcript_title", "participant", "interview_date"), "position, id"))),
    "decision": Spec("decisions", Decision, DecisionVersion, "decision_id",
                     ("title", "question", "outcome", "rationale", "decided_on", "decided_by"),
                     (Child("evidence", "decision_evidence", ("highlight_id", "stance", "position", "quote",
                                                              "transcript_title", "participant", "interview_date"),
                            "position, id"),
                      Child("links", "decision_links", ("report_id", "finding_id", "report_title", "finding_title"),
                            "created_at, id"))),
    "transcript": Spec("transcripts", Transcript, TranscriptVersion, "transcript_id",
                       ("title", "participant", "interview_date", "recording_url", "body", "segments"),
                       (Child("highlights", "highlights", ("start_offset", "end_offset", "start_ms", "end_ms", "text"),
                              "start_offset NULLS LAST, id", compared=False,
                              source="SELECT h.id, h.start_offset, h.end_offset, h.start_ms, h.end_ms, h.text "
                                     "FROM highlights h WHERE h.transcript_id = x.id"),)),
    "tag": Spec("tags", Tag, TagVersion, "tag_id", ("name", "color", "description"),
                (Child("highlights", "highlight_tags", ("project_id",), "id",
                       source="SELECT h.id, h.project_id FROM highlight_tags ht JOIN highlights h ON h.id = ht.highlight_id "
                              "WHERE ht.tag_id = x.id"),)),
}


def _rows_sql(spec: Spec, c: Child) -> str:
    src = c.source or f"SELECT * FROM {c.table} c0 WHERE c0.{spec.fk} = x.id"
    order = ", ".join("c." + o.strip() for o in c.order.split(","))
    return (f"COALESCE((SELECT jsonb_agg(to_jsonb(c) - 'search' ORDER BY {order}) FROM ({src}) c), '[]'::jsonb)")


def snapshot(db: Session, kind: str, item_id) -> dict | None:
    """The item's state, in the same shape the migrations gave the first versions."""
    spec = SPECS[kind]
    parts = ", ".join(f"'{c.key}', {_rows_sql(spec, c)}" for c in spec.children)
    row = db.execute(text(f"SELECT jsonb_build_object('item', to_jsonb(x) - 'updated_at' - 'search', {parts}) "
                          f"FROM {spec.table} x WHERE x.id = :id"), {"id": item_id}).first()
    return row[0] if row else None


def content(kind: str, snap: dict) -> tuple:
    """What a version is about, to tell two snapshots apart (not timestamps, status or owner)."""
    spec = SPECS[kind]
    item = snap.get("item") or {}
    return (tuple(item.get(f) for f in spec.fields),
            tuple(tuple((r.get("id"),) + tuple(r.get(f) for f in c.fields) for r in snap.get(c.key) or [])
                  for c in spec.children if c.compared))


# --- saving versions -------------------------------------------------------------------------------------------

def record(db: Session, kind: str, item_id, actor_id=None, *, note: str | None = None, new: bool = False) -> bool:
    """Save the item's current state as a version, unless it is the same as the newest one. True if saved."""
    spec = SPECS[kind]
    vt = spec.version_model.__tablename__
    snap = snapshot(db, kind, item_id)
    if snap is None:
        return False
    latest = db.execute(text(f"SELECT id, snapshot, saved_by, saved_at, note FROM {vt} WHERE {spec.fk} = :id "
                             f"ORDER BY saved_at DESC, created_at DESC LIMIT 1"), {"id": item_id}).first()
    if latest is not None and content(kind, latest.snapshot) == content(kind, snap) and note is None:
        return False
    now = datetime.now(timezone.utc)
    if (latest is not None and not new and note is None and latest.note is None and actor_id is not None
            and latest.saved_by == actor_id and now - latest.saved_at < EDIT_WINDOW):
        db.execute(text(f"UPDATE {vt} SET snapshot = CAST(:s AS jsonb), saved_at = :now WHERE id = :vid"),
                   {"s": json.dumps(snap), "now": now, "vid": latest.id})
    else:
        db.execute(text(f"INSERT INTO {vt} ({spec.fk}, snapshot, note, saved_by, created_at, saved_at) "
                        f"VALUES (:id, CAST(:s AS jsonb), :note, :by, :now, :now)"),
                   {"id": item_id, "s": json.dumps(snap), "note": note, "by": actor_id, "now": now})
        db.execute(text(f"DELETE FROM {vt} WHERE {spec.fk} = :id AND id IN (SELECT id FROM {vt} WHERE {spec.fk} = :id "
                        f"ORDER BY saved_at DESC, created_at DESC OFFSET :keep)"),
                   {"id": item_id, "keep": KEEP.get(kind, MAX_VERSIONS)})
    return True


def touch(db: Session, kind: str, item_id) -> None:
    """Mark an item as changed in this transaction (for changes made with plain SQL)."""
    db.info.setdefault("versions_touched", set()).add((kind, item_id))


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _ctx) -> None:
    touched = session.info.setdefault("versions_touched", set())
    gone = {o.id for o in session.deleted if isinstance(o, (Report, Decision, Transcript, Tag))}
    for o in itertools.chain(session.new, session.dirty, session.deleted):
        if isinstance(o, Highlight):
            if o not in session.deleted:  # a deleted highlight's links go with it (the bin keeps them)
                hist = inspect(o).attrs.tags.history
                for t in itertools.chain(hist.added or (), hist.deleted or ()):
                    if t.id is not None and t.id not in gone:
                        touched.add(("tag", t.id))
            continue
        if isinstance(o, Transcript):
            ref = ("transcript", o.id)
        elif isinstance(o, Tag):
            ref = ("tag", o.id)
        elif isinstance(o, Report):
            ref = ("report", o.id)
        elif isinstance(o, (ReportFinding, ReportQuote)):
            ref = ("report", o.report_id)
        elif isinstance(o, Decision):
            ref = ("decision", o.id)
        elif isinstance(o, (DecisionEvidence, DecisionLink)):
            ref = ("decision", o.decision_id)
        else:
            continue
        if ref[1] is not None and ref[1] not in gone:
            touched.add(ref)


@event.listens_for(Session, "before_commit")
def _before_commit(session: Session) -> None:
    if not session.info.get("versions_touched") and not session.new and not session.dirty and not session.deleted:
        return
    session.flush()
    touched = session.info.pop("versions_touched", None)
    if not touched:
        return
    actor = session.info.get("actor_id")
    notes = session.info.pop("versions_notes", {})
    for kind, item_id in sorted(touched, key=str):
        record(session, kind, item_id, actor, note=notes.get((kind, item_id)), new=(kind, item_id) in notes)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop("versions_touched", None)
    session.info.pop("versions_notes", None)


# --- reading ---------------------------------------------------------------------------------------------------

@dataclass
class Version:
    v: object            # ReportVersion | DecisionVersion
    number: int          # 1 = oldest kept
    by: str | None
    changes: list[str]
    current: bool


def _line_changes(before: str, after: str) -> int:
    import difflib
    a, b = (before or "").split("\n"), (after or "").split("\n")
    n = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            n += max(i2 - i1, j2 - j1)
    return n


def _changes(kind: str, prev: dict | None, cur: dict, visible=None, exists=None) -> list[str]:
    """What changed from ``prev`` to ``cur``, in words. ``visible``: the project ids whose highlights may be counted
    (a tag's highlights in private projects the reader isn't in are left out), None for all."""
    if prev is None:
        return ["First saved version"]
    spec, out = SPECS[kind], []
    p_item, c_item = prev.get("item") or {}, cur.get("item") or {}
    names = {"decided_on": "decision date", "decided_by": "who decided", "interview_date": "interview date",
             "recording_url": "recording link", "color": "colour"}
    for f in spec.fields:
        if p_item.get(f) == c_item.get(f):
            continue
        if f == "body":
            n = _line_changes(p_item.get(f), c_item.get(f))
            out.append(f"Text changed ({n} line{'s' if n != 1 else ''})" if n else "Text changed")
        elif f == "segments":
            if p_item.get("body") == c_item.get("body"):
                out.append("Line times or checked marks changed")
        elif f == "name" and kind == "tag":
            out.append(f"Renamed from “{p_item.get(f)}” to “{c_item.get(f)}”")
        else:
            out.append(names.get(f, f).capitalize() + " changed")
    nouns = {"findings": ("finding", "findings"), "quotes": ("quote", "quotes"),
             "evidence": ("piece of evidence", "pieces of evidence"), "links": ("linked report", "linked reports"),
             "highlights": ("highlight", "highlights")}
    for c in spec.children:
        if not c.compared:
            continue
        rows = lambda snap: {r["id"]: r for r in snap.get(c.key) or []  # noqa: E731
                             if visible is None or kind != "tag" or r.get("project_id") in visible}
        before, after = rows(prev), rows(cur)
        one, many = nouns[c.key]
        gone_from = before.keys() - after.keys()
        if exists is not None:  # a deleted highlight wasn't untagged by anyone: don't count it
            gone_from = {i for i in gone_from if i in exists}
        added, removed = len(after.keys() - before.keys()), len(gone_from)
        changed = sum(1 for i in after.keys() & before.keys()
                      if tuple(after[i].get(f) for f in c.fields) != tuple(before[i].get(f) for f in c.fields))
        if kind == "tag":
            verbs = ((added, "tagged"), (removed, "untagged"))
        else:
            verbs = ((added, "added"), (removed, "removed"), (changed, "changed"))
        for n, verb in verbs:
            if n:
                out.append(f"{n} {one if n == 1 else many} {verb}")
    return out or ["No visible change"]


def history(db: Session, kind: str, item_id, visible=None) -> list[Version]:
    """Newest first. ``visible``: for tags, the project ids whose highlights the reader may see (None: all)."""
    spec = SPECS[kind]
    vm = spec.version_model
    rows = list(db.scalars(select(vm).where(getattr(vm, spec.fk) == item_id)
                           .order_by(vm.saved_at, vm.created_at)))
    names = {u.id: (u.name or u.email) for u in db.scalars(select(User).where(
        User.id.in_({r.saved_by for r in rows if r.saved_by})))}
    current = snapshot(db, kind, item_id)
    exists = None
    if kind == "tag":
        ids = {h["id"] for r in rows for h in r.snapshot.get("highlights") or []}
        exists = {str(i) for i in db.scalars(select(Highlight.id).where(Highlight.id.in_(ids)))} if ids else set()
    out, prev = [], None
    for i, r in enumerate(rows, 1):
        out.append(Version(r, i, names.get(r.saved_by), _changes(kind, prev, r.snapshot, visible, exists), False))
        prev = r.snapshot
    if out and current is not None and content(kind, out[-1].v.snapshot) == content(kind, current):
        out[-1].current = True
    return list(reversed(out))


def get(db: Session, kind: str, item_id, version_id) -> object:
    spec = SPECS[kind]
    v = db.get(spec.version_model, version_id)
    if v is None or getattr(v, spec.fk) != item_id:
        raise LookupError("version")
    return v


# --- restoring -------------------------------------------------------------------------------------------------

def restore(db: Session, kind: str, item, version, actor: User | None = None, visible=None):
    """Put the item back as ``version`` had it. The caller checks the plan and role, audits and commits.
    For tags, ``visible`` (the project ids the person restoring can see) limits which highlights are changed."""
    spec = SPECS[kind]
    record(db, kind, item.id, actor.id if actor else None)  # whatever isn't saved yet, so this can be undone
    if kind == "transcript":
        result = _restore_transcript(db, item, version.snapshot)
        _restored(db, kind, item, version)
        return result
    if kind == "tag":
        result = _restore_tag(db, item, version.snapshot, visible)
        _restored(db, kind, item, version)
        return result
    snap = version.snapshot
    saved = snap.get("item") or {}
    for f in spec.fields:
        value = saved.get(f)
        if f == "decided_on" and value:
            value = datetime.fromisoformat(value).date()
        setattr(item, f, value if value is not None or f in ("decided_on", "decided_by") else "")
    item.updated_at = func.now()
    db.flush()
    for c in spec.children:
        rows = snap.get(c.key) or []
        keep = [r["id"] for r in rows]
        db.execute(text(f"DELETE FROM {c.table} WHERE {spec.fk} = :id AND NOT (id::text = ANY(:keep))"),
                   {"id": item.id, "keep": keep})
        recycle_bin._insert(db, c.table, [{**r, spec.fk: str(item.id)} for r in rows], update=True)
    for o in list(db.identity_map.values()):  # children were changed with SQL: reload them when next read
        if isinstance(o, (ReportFinding, ReportQuote, DecisionEvidence, DecisionLink)):
            db.expire(o)
    _restored(db, kind, item, version)
    return None


def _restored(db: Session, kind: str, item, version) -> None:
    when = version.saved_at.astimezone(timezone.utc).strftime("%-d %b %Y, %H:%M")
    db.info.setdefault("versions_notes", {})[(kind, item.id)] = f"Restored the version saved {when} UTC"
    touch(db, kind, item.id)


@dataclass
class Placed:
    """What a transcript restore did to its highlights."""
    kept: int = 0       # back where the version had them
    found: int = 0      # made later, found again by their words
    unpinned: int = 0   # couldn't be placed: quote kept, no place in the text

    def sentence(self) -> str:
        parts = []
        if self.found:
            parts.append(f"{self.found} highlight{'s' if self.found != 1 else ''} made since were found again by their words")
        if self.unpinned:
            parts.append(f"{self.unpinned} highlight{'s' if self.unpinned != 1 else ''} couldn't be placed in this "
                         f"version's text and keep{'s' if self.unpinned == 1 else ''} {'its' if self.unpinned == 1 else 'their'} quote without a place")
        return ("; ".join(parts) + ".") if parts else ""


def _restore_transcript(db: Session, t: Transcript, snap: dict) -> Placed:
    from app import textmatch
    from app.importers.common import safe_ms
    db.refresh(t, with_for_update=True)  # nobody corrects a line while the text is being put back
    saved = snap.get("item") or {}
    body = saved.get("body") or ""
    if saved.get("title"):
        t.title = saved["title"]
    t.participant = saved.get("participant")
    t.interview_date = date.fromisoformat(saved["interview_date"]) if saved.get("interview_date") else None
    t.recording_url = saved.get("recording_url")
    t.segments = saved.get("segments")
    t.body = body
    t.updated_at = func.now()
    then = {r["id"]: r for r in snap.get("highlights") or []}
    placed = Placed()
    for h in db.scalars(select(Highlight).where(Highlight.transcript_id == t.id)):
        r = then.get(str(h.id))
        s, e = (r.get("start_offset"), r.get("end_offset")) if r else (None, None)
        if r and isinstance(s, int) and isinstance(e, int) and 0 <= s < e <= len(body):
            h.start_offset, h.end_offset, h.text = s, e, body[s:e]
            h.start_ms, h.end_ms = r.get("start_ms"), r.get("end_ms")
            placed.kept += 1
            continue
        quote = (r or {}).get("text") or h.text or ""
        span = textmatch.find_span(body, quote) if quote.strip() else None
        if span is not None and textmatch.find_span(body[span[1]:], quote) is None:
            h.start_offset, h.end_offset, h.text = span[0], span[1], body[span[0]:span[1]]
            h.start_ms = safe_ms(textmatch.ms_at_offset(t.segments, span[0])) if t.segments else h.start_ms
            placed.found += 1
        else:  # its words aren't in this text, or are there twice: keep the quote, take the place away
            if h.start_offset is not None:
                placed.unpinned += 1
            h.start_offset = h.end_offset = None
    _place_citations(db, t, body)
    return placed


def _place_citations(db: Session, t: Transcript, body: str) -> None:
    """Point every quote an AI answer or summary cited from this transcript at its words in the restored text,
    or mark it `edited` where the words aren't there (app/citations.py shows it as changed)."""
    import copy
    from app import citations
    for r in db.scalars(select(AIResult).where(AIResult.project_id == t.project_id,
                                               AIResult.kind.in_(("answer", "summary")))).all():
        if r.kind == "summary" and r.transcript_id != t.id:
            continue
        data = copy.deepcopy(r.result or {})
        touched = False
        for c in data.get("citations" if r.kind == "answer" else "key_points") or []:
            if r.kind == "answer" and c.get("transcript_id") != str(t.id):
                continue
            a, b = c.get("start_offset"), c.get("end_offset")
            if not isinstance(a, int) or not isinstance(b, int):
                continue
            place = citations.locate(body, c.get("quote", ""), a, b)
            if place.status in ("exact", "moved"):
                c["start_offset"], c["end_offset"] = place.start, place.end
                c.pop("edited", None)
            else:
                c["edited"] = True
            touched = True
        if touched:
            r.result = data


def _restore_tag(db: Session, tag: Tag, snap: dict, visible) -> tuple[int, int]:
    """Put back the tag's name, colour and description, and which highlights carry it (only those that still exist,
    in projects in ``visible``, or all when None). Returns (tagged, untagged)."""
    saved = snap.get("item") or {}
    if saved.get("name"):
        tag.name = saved["name"]
    tag.color = saved.get("color")
    tag.description = saved.get("description")
    db.flush()  # a name another tag has taken since fails here, before any highlight changes
    want = {r["id"] for r in snap.get("highlights") or []}
    have = {str(i): p for i, p in db.execute(text(
        "SELECT h.id, h.project_id FROM highlight_tags ht JOIN highlights h ON h.id = ht.highlight_id "
        "WHERE ht.tag_id = :t"), {"t": tag.id}).all()}
    ok = (lambda pid: True) if visible is None else (lambda pid: pid in visible)  # noqa: E731
    off = [i for i, p in have.items() if i not in want and ok(p)]
    on = [i for i, p in db.execute(text("SELECT h.id, h.project_id FROM highlights h JOIN projects p ON p.id = h.project_id "
                                        "WHERE h.id::text = ANY(:ids) AND p.workspace_id = :ws"),
                                   {"ids": sorted(want - have.keys()), "ws": tag.workspace_id}).all()
          if ok(p) and (tag.project_id is None or p == tag.project_id)]
    if off:
        db.execute(text("DELETE FROM highlight_tags WHERE tag_id = :t AND highlight_id::text = ANY(:ids)"),
                   {"t": tag.id, "ids": off})
    if on:
        db.execute(text("INSERT INTO highlight_tags (highlight_id, tag_id) SELECT CAST(i AS uuid), :t "
                        "FROM unnest(CAST(:ids AS text[])) i ON CONFLICT DO NOTHING"), {"t": tag.id, "ids": [str(i) for i in on]})
    for o in list(db.identity_map.values()):  # links changed with SQL: read highlights' tags again
        if isinstance(o, Highlight):
            db.expire(o, ["tags"])
    return len(on), len(off)


def note_actor(db: Session, user: User | None) -> None:
    """Who is changing things in this session, for the versions it saves."""
    db.info["actor_id"] = user.id if user else None



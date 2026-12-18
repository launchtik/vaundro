"""Version history for reports and decision notes: every saved state, who saved it and when, and a way back.

Versions are written by the database session itself (the hooks at the bottom), so no route can forget: when a
transaction that changed a report (its text, findings or quotes) or a decision note (its text, evidence or linked
reports) commits, the item's new state is saved. One person's edits within EDIT_WINDOW share a version, so a
history reads as editing sessions, not keystrokes. Each item keeps its newest MAX_VERSIONS.

Restoring a version puts back the text and the findings, quotes, evidence and links it had, with their ids, and is
itself saved as a new version, so a restore can be undone. A quote whose highlight has been deleted since comes
back as its saved copy, like any quote of a deleted highlight. A decision's status and owner are not part of its
versions: they have their own history on the page, and a restore leaves them as they are.

Plans: versions are kept on every plan, so moving up shows the history from before. Seeing and restoring them is
the "version_history" feature (Team and Business; every self-hosted install). Versions go with their item into the
recycle bin and come back with it; deleting it for good deletes them.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app import recycle_bin
from app.models import (Decision, DecisionEvidence, DecisionLink, DecisionVersion, Report, ReportFinding,
                        ReportQuote, ReportVersion, User)

FEATURE = "version_history"
EDIT_WINDOW = timedelta(minutes=10)
MAX_VERSIONS = 200


@dataclass(frozen=True)
class Child:
    key: str               # name in the snapshot
    table: str
    fields: tuple[str, ...]  # what a version keeps and puts back (besides id)
    order: str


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
}


def snapshot(db: Session, kind: str, item_id) -> dict | None:
    """The item's state, in the same shape the migration gave the first versions."""
    spec = SPECS[kind]
    parts = ", ".join(
        f"'{c.key}', COALESCE((SELECT jsonb_agg(to_jsonb(c) ORDER BY {', '.join('c.' + o.strip() for o in c.order.split(','))}) "
        f"FROM {c.table} c WHERE c.{spec.fk} = x.id), '[]'::jsonb)" for c in spec.children)
    row = db.execute(text(f"SELECT jsonb_build_object('item', to_jsonb(x) - 'updated_at', {parts}) "
                          f"FROM {spec.table} x WHERE x.id = :id"), {"id": item_id}).first()
    return row[0] if row else None


def content(kind: str, snap: dict) -> tuple:
    """What a version is about, to tell two snapshots apart (not timestamps, status or owner)."""
    spec = SPECS[kind]
    item = snap.get("item") or {}
    return (tuple(item.get(f) for f in spec.fields),
            tuple(tuple((r.get("id"),) + tuple(r.get(f) for f in c.fields) for r in snap.get(c.key) or [])
                  for c in spec.children))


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
                        f"ORDER BY saved_at DESC, created_at DESC OFFSET :keep)"), {"id": item_id, "keep": MAX_VERSIONS})
    return True


def touch(db: Session, kind: str, item_id) -> None:
    """Mark an item as changed in this transaction (for changes made with plain SQL)."""
    db.info.setdefault("versions_touched", set()).add((kind, item_id))


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _ctx) -> None:
    touched = session.info.setdefault("versions_touched", set())
    gone = {o.id for o in session.deleted if isinstance(o, (Report, Decision))}
    for o in itertools.chain(session.new, session.dirty, session.deleted):
        if isinstance(o, Report):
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


def _changes(kind: str, prev: dict | None, cur: dict) -> list[str]:
    if prev is None:
        return ["First saved version"]
    spec, out = SPECS[kind], []
    p_item, c_item = prev.get("item") or {}, cur.get("item") or {}
    names = {"decided_on": "decision date", "decided_by": "who decided"}
    for f in spec.fields:
        if p_item.get(f) != c_item.get(f):
            out.append(names.get(f, f).capitalize() + " changed")
    nouns = {"findings": ("finding", "findings"), "quotes": ("quote", "quotes"),
             "evidence": ("piece of evidence", "pieces of evidence"), "links": ("linked report", "linked reports")}
    for c in spec.children:
        before = {r["id"]: r for r in prev.get(c.key) or []}
        after = {r["id"]: r for r in cur.get(c.key) or []}
        one, many = nouns[c.key]
        added, removed = len(after.keys() - before.keys()), len(before.keys() - after.keys())
        changed = sum(1 for i in after.keys() & before.keys()
                      if tuple(after[i].get(f) for f in c.fields) != tuple(before[i].get(f) for f in c.fields))
        for n, verb in ((added, "added"), (removed, "removed"), (changed, "changed")):
            if n:
                out.append(f"{n} {one if n == 1 else many} {verb}")
    return out or ["No visible change"]


def history(db: Session, kind: str, item_id) -> list[Version]:
    """Newest first."""
    spec = SPECS[kind]
    vm = spec.version_model
    rows = list(db.scalars(select(vm).where(getattr(vm, spec.fk) == item_id)
                           .order_by(vm.saved_at, vm.created_at)))
    names = {u.id: (u.name or u.email) for u in db.scalars(select(User).where(
        User.id.in_({r.saved_by for r in rows if r.saved_by})))}
    current = snapshot(db, kind, item_id)
    out, prev = [], None
    for i, r in enumerate(rows, 1):
        out.append(Version(r, i, names.get(r.saved_by), _changes(kind, prev, r.snapshot), False))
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

def restore(db: Session, kind: str, item, version, actor: User | None = None) -> None:
    """Put the item back as ``version`` had it. The caller checks the plan and role, audits and commits."""
    spec = SPECS[kind]
    record(db, kind, item.id, actor.id if actor else None)  # whatever isn't saved yet, so this can be undone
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
    when = version.saved_at.astimezone(timezone.utc).strftime("%-d %b %Y, %H:%M")
    db.info.setdefault("versions_notes", {})[(kind, item.id)] = f"Restored the version saved {when} UTC"
    touch(db, kind, item.id)


def note_actor(db: Session, user: User | None) -> None:
    """Who is changing things in this session, for the versions it saves."""
    db.info["actor_id"] = user.id if user else None



"""The recycle bin: deleted projects, interviews, highlights, tags, reports and decision notes can be brought back
for BIN_DAYS (30 by default) before they are deleted for good. Every plan has it, and so does every self-hosted
install.

How it works. Deleting still deletes: the rows leave their tables at once, so search, counts, AI analysis, MCP,
exports and private-project rules never need to know about the bin. Just before the delete, ``put()`` copies the
item's row and every row that the database would delete with it (found from the foreign keys marked ON DELETE
CASCADE: an interview's highlights and their tags, a project's interviews, reports, decision notes, members ...)
into one ``bin_items`` row, together with the rows that only pointed at it (ON DELETE SET NULL: a report quote's
link to a deleted highlight, say). ``restore()`` puts the rows back with their own ids, parents first, and links
those pointers up again. Because it reads the foreign keys from the database, a table added later (comments,
say) goes into the bin with its parent without any change here.

On the way back, a row whose parent is no longer there is left out (a tag link to a tag deleted since), and a
pointer to something gone stays empty. If the item itself can't come back (its interview or project is in the bin
too, or a tag of the same name was made since), nothing changes and the message says what to do first.

Who sees what. The bin page is for editors and owners. An item from a private project is shown only to the people
who could see that project: while the project exists, by the usual rule (app/auth.can_see_project); while the
project itself is in the bin, by who was on it when it was deleted. "Delete forever" removes an item at once (for
data someone asked to have removed); owners can empty the whole bin. Expired items are deleted by
``purge_expired()``, which runs every hour in the server, on every visit to the bin, and as ``vaundro bin purge``.

What's in the bin is still in the database, so it is in the nightly backups taken while it is there (docs/backups.md)
and goes with the workspace when the workspace is deleted. It is not in the workspace export.
Not here: deleting a whole workspace or account is still final, after its own confirmation (app/deletion.py).
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app import audit, auth
from app.config import get_settings
from app.models import BinItem, Highlight, HighlightTag, Project, ProjectMember, Report, ReportFinding, Transcript, User

log = logging.getLogger(__name__)

KINDS = {  # kind -> (table, what people call it)
    "project": ("projects", "project"),
    "transcript": ("transcripts", "interview"),
    "highlight": ("highlights", "highlight"),
    "tag": ("tags", "tag"),
    "report": ("reports", "report"),
    "decision": ("decisions", "decision note"),
}
TABLE_KIND = {table: kind for kind, (table, _) in KINDS.items()}
# Never copied: a recording waiting to be transcribed is deleted with its project, as before (it can be large,
# and a restored job would try to run again), files waiting in an import preview, and the bin itself.
SKIP_TABLES = frozenset({"transcription_jobs", "transcription_audio", "bin_items", "import_staged_files",
                         "meaning_items", "meaning_vectors"})  # made again from what is restored


class BinError(ValueError):
    """Something in the bin that can't be done; the message says why in plain words."""


def enabled() -> bool:
    return get_settings().bin_days > 0


def days() -> int:
    return get_settings().bin_days


# --- the schema, read once from Postgres ---------------------------------------------------------------------

@dataclass(frozen=True)
class FK:
    child: str
    child_cols: tuple[str, ...]
    parent: str
    parent_cols: tuple[str, ...]
    on_delete: str  # c cascade, n set null, d set default, a no action, r restrict


@dataclass(frozen=True)
class Schema:
    fks: tuple[FK, ...]
    columns: dict  # table -> insertable columns (no generated or GENERATED ALWAYS identity columns)
    pkeys: dict    # table -> primary key columns

    def children(self, parent: str) -> list[FK]:
        return [f for f in self.fks if f.parent == parent and f.child not in SKIP_TABLES]

    def parents(self, child: str) -> list[FK]:
        return [f for f in self.fks if f.child == child]


@lru_cache(maxsize=1)
def _schema_for(url: str) -> Schema:
    from app.db import engine
    with engine.connect() as c:
        fks = tuple(FK(r.child, tuple(r.child_cols), r.parent, tuple(r.parent_cols), r.confdeltype)
                    for r in c.execute(text("""
            SELECT cl.relname AS child, pl.relname AS parent, co.confdeltype,
                   ARRAY(SELECT a.attname::text FROM unnest(co.conkey) WITH ORDINALITY k(n, i)
                         JOIN pg_attribute a ON a.attrelid = co.conrelid AND a.attnum = k.n ORDER BY k.i) AS child_cols,
                   ARRAY(SELECT a.attname::text FROM unnest(co.confkey) WITH ORDINALITY k(n, i)
                         JOIN pg_attribute a ON a.attrelid = co.confrelid AND a.attnum = k.n ORDER BY k.i) AS parent_cols
            FROM pg_constraint co
            JOIN pg_class cl ON cl.oid = co.conrelid
            JOIN pg_class pl ON pl.oid = co.confrelid
            WHERE co.contype = 'f' AND cl.relnamespace = 'public'::regnamespace
            ORDER BY cl.relname, co.conname""")))
        columns: dict[str, list[str]] = {}
        for r in c.execute(text("""
            SELECT cl.relname AS tab, a.attname AS col FROM pg_attribute a JOIN pg_class cl ON cl.oid = a.attrelid
            WHERE cl.relnamespace = 'public'::regnamespace AND cl.relkind = 'r' AND a.attnum > 0
              AND NOT a.attisdropped AND a.attgenerated = '' AND a.attidentity <> 'a'
            ORDER BY cl.relname, a.attnum""")):
            columns.setdefault(r.tab, []).append(r.col)
        pkeys: dict[str, list[str]] = {}
        for r in c.execute(text("""
            SELECT cl.relname AS tab, a.attname AS col FROM pg_index i JOIN pg_class cl ON cl.oid = i.indrelid
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
            WHERE i.indisprimary AND cl.relnamespace = 'public'::regnamespace
            ORDER BY cl.relname, array_position(i.indkey::int2[], a.attnum)""")):
            pkeys.setdefault(r.tab, []).append(r.col)
    return Schema(fks, {k: tuple(v) for k, v in columns.items()}, {k: tuple(v) for k, v in pkeys.items()})


def schema() -> Schema:
    return _schema_for(get_settings().database_url)


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _key(cols: tuple[str, ...], row: dict) -> str:
    return "|".join("" if row.get(c) is None else str(row[c]) for c in cols)


def _expr(alias: str, cols: tuple[str, ...]) -> str:
    """The text form of ``cols`` that _key() makes, so rows can be matched with = ANY(:keys)."""
    return " || '|' || ".join(f"COALESCE({alias}.{_q(c)}::text, '')" for c in cols)


# --- copying an item and what goes with it -----------------------------------------------------------------

def capture(db: Session, table: str, item_id: uuid.UUID) -> dict:
    """The item's row, every row the database deletes with it, and the pointers to them that it empties.

    Shape: {"root": [table, id], "tables": {table: [row, ...]}, "links": [{"table", "key": {...}, "set": {...},
    "parent", "parent_cols"}]}. Rows are as Postgres turns them into JSON (to_jsonb)."""
    sc = schema()
    db.flush()
    pk_of = sc.pkeys
    rows: dict[str, dict[str, dict]] = {}

    def add(t: str, found: list[dict]) -> list[dict]:
        bucket, new = rows.setdefault(t, {}), []
        for row in found:
            k = _key(pk_of[t], row)
            if k not in bucket:
                bucket[k] = row
                new.append(row)
        return new

    root = [r[0] for r in db.execute(text(f"SELECT to_jsonb(x) FROM {_q(table)} x WHERE x.id = :id"),
                                     {"id": item_id})]
    if not root:
        raise LookupError(table)
    queue = [(table, add(table, root))]
    if table == "projects":  # answers across projects name it in an id list, not a foreign key; a trigger deletes them
        for t in ACROSS_PROJECTS:
            queue.append((t, add(t, [r[0] for r in db.execute(text(
                f"SELECT to_jsonb(x) FROM {t} x WHERE x.project_ids @> ARRAY[CAST(:id AS uuid)]"), {"id": item_id})])))
    pointers: list[tuple[FK, list[dict]]] = []
    while queue:
        t, new = queue.pop(0)
        if not new:
            continue
        for fk in sc.children(t):
            keys = list({_key(fk.parent_cols, r) for r in new})
            match = f"{_expr('c', fk.child_cols)} = ANY(:keys)"
            if fk.on_delete == "c":
                found = [r[0] for r in db.execute(text(f"SELECT to_jsonb(c) FROM {_q(fk.child)} c WHERE {match}"),
                                                  {"keys": keys})]
                queue.append((fk.child, add(fk.child, found)))
            elif fk.on_delete in ("n", "d") and fk.child in pk_of:
                found = [r[0] for r in db.execute(text(f"SELECT to_jsonb(c) FROM {_q(fk.child)} c WHERE {match}"),
                                                  {"keys": keys})]
                pointers.append((fk, found))
    links = []
    for fk, found in pointers:
        pk = pk_of[fk.child]
        for row in found:
            if _key(pk, row) in rows.get(fk.child, {}):
                continue  # deleted along with the item, so it comes back whole
            links.append({"table": fk.child, "key": {c: row[c] for c in pk},
                          "set": {c: row[c] for c in fk.child_cols}, "parent": fk.parent,
                          "parent_cols": list(fk.parent_cols)})
    return {"root": [table, str(item_id)], "tables": {t: list(b.values()) for t, b in rows.items()}, "links": links}


ACROSS_PROJECTS = ("cross_answers", "evidence_checks")


def _order(tables: list[str]) -> list[str]:
    """Parents before children, among the tables in a snapshot."""
    sc, todo, done = schema(), list(tables), []
    while todo:
        for t in todo:
            if all(f.parent == t or f.parent not in todo for f in sc.parents(t)):
                done.append(t)
                todo.remove(t)
                break
        else:  # a loop of foreign keys: put the rest in any order (none in Vaundro's schema)
            done.extend(todo)
            break
    return done


def _exists(fk: FK, alias: str) -> str:
    cond = " AND ".join(f"p.{_q(pc)} = {alias}.{_q(cc)}" for cc, pc in zip(fk.child_cols, fk.parent_cols))
    return f"EXISTS (SELECT 1 FROM {_q(fk.parent)} p WHERE {cond})"


def _insert(db: Session, table: str, rows: list[dict], *, update: bool = False) -> int:
    """Insert rows (as to_jsonb gave them) that aren't there yet; with ``update``, overwrite those that are."""
    sc = schema()
    cols = sc.columns.get(table)
    if not cols or not rows:
        return 0
    nullable_fks = [f for f in sc.parents(table) if f.on_delete in ("n", "d")]
    required_fks = [f for f in sc.parents(table) if f.on_delete not in ("n", "d")]
    exprs = []
    for c in cols:
        guards = [f for f in nullable_fks if c in f.child_cols]
        if guards:  # what it pointed at may be gone (a user, a highlight): then it is left empty
            cond = " AND ".join(_exists(f, "r") for f in guards)
            exprs.append(f"CASE WHEN r.{_q(c)} IS NULL OR ({cond}) THEN r.{_q(c)} END")
        else:
            exprs.append(f"r.{_q(c)}")
    where = " AND ".join(
        "(" + " OR ".join(f"r.{_q(c)} IS NULL" for c in f.child_cols) + f" OR {_exists(f, 'r')})"
        for f in required_fks) or "TRUE"
    sql = (f"INSERT INTO {_q(table)} ({', '.join(_q(c) for c in cols)}) SELECT {', '.join(exprs)} "
           f"FROM jsonb_populate_recordset(NULL::{_q(table)}, CAST(:rows AS jsonb)) r WHERE {where} "
           + (f"ON CONFLICT ({', '.join(_q(c) for c in sc.pkeys[table])}) DO UPDATE SET "
              + ", ".join(f"{_q(c)} = EXCLUDED.{_q(c)}" for c in cols if c not in sc.pkeys[table])
              if update else "ON CONFLICT DO NOTHING"))
    return db.execute(text(sql), {"rows": json.dumps(rows)}).rowcount


def _relink(db: Session, link: dict) -> bool:
    """Point a row back at what was restored. False if that row isn't there (it may be in the bin itself)."""
    table, key, sets = link["table"], link["key"], link["set"]
    if table not in schema().columns:
        return True
    row = {**key, **sets}
    there = " AND ".join(f"x.{_q(c)} = r.{_q(c)}" for c in key)
    if db.execute(text(f"SELECT 1 FROM {_q(table)} x, jsonb_populate_record(NULL::{_q(table)}, CAST(:row AS jsonb)) r "
                       f"WHERE {there}"), {"row": json.dumps(row)}).first() is None:
        return False
    match = " AND ".join(f"x.{_q(c)} = r.{_q(c)}" for c in key)
    empty = " AND ".join(f"x.{_q(c)} IS NULL" for c in sets)
    exists = " AND ".join(f"p.{_q(pc)} = r.{_q(cc)}" for cc, pc in zip(sets, link["parent_cols"]))
    db.execute(text(
        f"UPDATE {_q(table)} x SET {', '.join(f'{_q(c)} = r.{_q(c)}' for c in sets)} "
        f"FROM jsonb_populate_record(NULL::{_q(table)}, CAST(:row AS jsonb)) r "
        f"WHERE {match} AND {empty} AND EXISTS (SELECT 1 FROM {_q(link['parent'])} p WHERE {exists})"),
        {"row": json.dumps(row)})
    return True


def _relink_in_bin(db: Session, ws_id, links: list[dict]) -> None:
    """Pointers whose rows are in the bin themselves (a decision note's link to a report, with the note deleted
    after the report): fix the copy in the bin, so the row comes back pointing at the restored item."""
    if not links:
        return
    for other in db.scalars(select(BinItem).where(BinItem.workspace_id == ws_id)):
        snap, changed = other.snapshot, False
        for link in links:
            for row in snap.get("tables", {}).get(link["table"], []):
                if all(str(row.get(c)) == str(v) for c, v in link["key"].items()) and \
                        all(row.get(c) is None for c in link["set"]):
                    row.update(link["set"])
                    changed = True
        if changed:
            other.snapshot = dict(snap)
            flag_modified(other, "snapshot")
    db.flush()


def put_back(db: Session, snap: dict, ws_id=None) -> bool:
    """Insert a snapshot's rows again and link pointers back up. True if the item itself is back."""
    tables = snap["tables"]
    for t in _order(list(tables)):
        while _insert(db, t, tables[t]):  # again: a reply's parent comment goes in with it, unseen by its own INSERT
            pass
    for t in ACROSS_PROJECTS:  # an answer whose other project is gone meanwhile stays gone, as the trigger would have it
        if ids := [r["id"] for r in tables.get(t, [])]:
            db.execute(text(f"DELETE FROM {t} x WHERE x.id = ANY(CAST(:ids AS uuid[])) AND EXISTS ("
                            "SELECT 1 FROM unnest(x.project_ids) i WHERE NOT EXISTS (SELECT 1 FROM projects p WHERE p.id = i))"),
                       {"ids": ids})
    missing = [link for link in snap.get("links", []) if not _relink(db, link)]
    if ws_id is not None:
        _relink_in_bin(db, ws_id, missing)
    table, item_id = snap["root"]
    return db.execute(text(f"SELECT 1 FROM {_q(table)} WHERE id = :id"), {"id": item_id}).first() is not None


# --- putting things in the bin -------------------------------------------------------------------------------

def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _describe(db: Session, kind: str, obj) -> tuple[str, str | None]:
    if kind == "project":
        n_t = db.scalar(select(func.count()).select_from(Transcript).where(Transcript.project_id == obj.id)) or 0
        n_h = db.scalar(select(func.count()).select_from(Highlight).where(Highlight.project_id == obj.id)) or 0
        n_r = db.scalar(select(func.count()).select_from(Report).where(Report.project_id == obj.id)) or 0
        parts = [_plural(n_t, "interview"), _plural(n_h, "highlight")] + ([_plural(n_r, "report")] if n_r else [])
        return obj.name, ", ".join(parts)
    if kind == "transcript":
        n = db.scalar(select(func.count()).select_from(Highlight).where(Highlight.transcript_id == obj.id)) or 0
        return obj.title, (_plural(n, "highlight") if n else None)
    if kind == "highlight":
        where = db.get(Transcript, obj.transcript_id).title if obj.transcript_id else None
        return audit.preview(obj.text, 120), (f"From “{where}”" if where else None)
    if kind == "tag":
        n = db.scalar(select(func.count()).select_from(HighlightTag)
                      .where(HighlightTag.tag_id == obj.id)) or 0
        return obj.name, (f"On {_plural(n, 'highlight')}" if n else None)
    if kind == "report":
        n = db.scalar(select(func.count()).select_from(ReportFinding).where(ReportFinding.report_id == obj.id)) or 0
        return obj.title, (_plural(n, "finding") if n else None)
    if kind == "decision":
        return obj.title, obj.status.capitalize()
    raise ValueError(kind)


def _workspace_and_project(db: Session, kind: str, obj) -> tuple[uuid.UUID, uuid.UUID | None]:
    if kind == "project":
        return obj.workspace_id, obj.id
    if kind == "tag":
        return obj.workspace_id, obj.project_id
    p = db.get(Project, obj.project_id)
    return p.workspace_id, p.id


def put(db: Session, kind: str, obj, *, actor: User | None = None) -> BinItem | None:
    """Delete ``obj`` (a Project, Transcript, Highlight, Tag, Report or Decision), keeping a copy in the bin.
    With BIN_DAYS=0 it is just deleted. The caller records the deletion in the audit log and commits."""
    if kind not in KINDS:
        raise ValueError(kind)
    if not enabled():
        db.delete(obj)
        db.flush()
        return None
    ws_id, project_id = _workspace_and_project(db, kind, obj)
    title, detail = _describe(db, kind, obj)
    private, people = False, []
    p = db.get(Project, project_id) if project_id else None
    if p is not None and p.private:
        private = True
        people = list(db.scalars(select(ProjectMember.user_id).where(ProjectMember.project_id == p.id)))
    if kind == "project":  # stopped first, so a restored project never brings a public link back
        from app import report_shares
        report_shares.project_deleted(db, obj.id)
    from app import portals  # the same for client portals (step 78)
    if kind == "project":
        portals.project_deleted(db, obj.id)
    elif kind == "report":
        portals.report_deleted(db, obj)
    snap = capture(db, KINDS[kind][0], obj.id)
    db.delete(obj)
    db.flush()
    now = datetime.now(timezone.utc)
    item = BinItem(workspace_id=ws_id, project_id=project_id, kind=kind, item_id=obj.id, title=title or "Untitled",
                   detail=detail, private_project=private, project_people=people, snapshot=snap,
                   deleted_by=actor.id if actor else None, deleted_at=now, purge_after=now + timedelta(days=days()))
    db.add(item)
    db.flush()
    return item


# --- reading the bin -----------------------------------------------------------------------------------------

@dataclass
class Entry:
    item: BinItem
    noun: str                 # "interview"
    project_name: str | None  # where it was
    project_in_bin: bool
    deleted_by_name: str | None
    days_left: int


def _project_names(db: Session, ids: set) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    names = {pid: (name, False) for pid, name in db.execute(select(Project.id, Project.name).where(Project.id.in_(ids)))}
    for b in db.scalars(select(BinItem).where(BinItem.kind == "project", BinItem.item_id.in_(ids - set(names)))):
        names[b.item_id] = (b.title, True)
    return names


def can_see(db: Session, user: User, role: str | None, b: BinItem) -> bool:
    if not auth.has_role(role, "editor"):
        return False
    if b.project_id is None:
        return True
    p = db.get(Project, b.project_id)
    if p is not None:  # an owner may have made them a viewer on this project (auth.project_role)
        return auth.can_see_project(db, user, p, role) and auth.has_role(auth.project_role(db, user, p, role), "editor")
    return not b.private_project or role == "owner" or user.id in (b.project_people or [])


def entries(db: Session, ws_id: uuid.UUID, user: User, role: str | None) -> list[Entry]:
    purge_expired(db)
    items = [b for b in db.scalars(select(BinItem).where(BinItem.workspace_id == ws_id)
                                    .order_by(BinItem.deleted_at.desc(), BinItem.id))
             if can_see(db, user, role, b)]
    names = _project_names(db, {b.project_id for b in items if b.kind != "project"})
    people = {u.id: (u.name or u.email) for u in db.scalars(select(User).where(
        User.id.in_({b.deleted_by for b in items if b.deleted_by})))}
    now = datetime.now(timezone.utc)
    out = []
    for b in items:
        pname, in_bin = names.get(b.project_id, (None, False)) if b.kind != "project" else (None, False)
        left = max(0, -(-int((b.purge_after - now).total_seconds()) // 86400))  # whole days, rounded up
        out.append(Entry(b, KINDS[b.kind][1], pname, in_bin, people.get(b.deleted_by), left))
    return out


def get(db: Session, ws_id: uuid.UUID, entry_id: uuid.UUID, user: User, role: str | None) -> BinItem:
    b = db.get(BinItem, entry_id)
    if b is None or b.workspace_id != ws_id or not can_see(db, user, role, b):
        raise LookupError("bin item")
    return b


def count(db: Session, ws_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(BinItem).where(BinItem.workspace_id == ws_id)) or 0


# --- bringing back and deleting for good ---------------------------------------------------------------------

def _why_not(db: Session, b: BinItem) -> str:
    """Why the item didn't come back: its parent is gone, or a tag of the same name exists."""
    table, item_id = b.snapshot["root"]
    row = next((r for r in b.snapshot["tables"].get(table, []) if str(r.get("id")) == item_id), None) or {}
    for fk in schema().parents(table):
        if fk.on_delete in ("n", "d"):
            continue
        vals = [row.get(c) for c in fk.child_cols]
        if any(v is None for v in vals):
            continue
        cond = " AND ".join(f"{_q(pc)} = :v{i}" for i, pc in enumerate(fk.parent_cols))
        if db.execute(text(f"SELECT 1 FROM {_q(fk.parent)} WHERE {cond}"),
                      {f"v{i}": v for i, v in enumerate(vals)}).first() is None:
            noun = KINDS[TABLE_KIND[fk.parent]][1] if fk.parent in TABLE_KIND else "parent"
            parent_bin = db.scalar(select(BinItem).where(BinItem.workspace_id == b.workspace_id,
                                                         BinItem.item_id == uuid.UUID(str(vals[0]))))
            if parent_bin is not None:
                return f"Its {noun} “{parent_bin.title}” is in the recycle bin too. Restore that first."
            return f"Its {noun} has been deleted for good, so it can't come back."
    if b.kind == "tag":
        return (f"There is already a tag called “{b.title}” here. Rename that tag, then restore this one "
                "to put it back on its highlights.")
    return "Something with the same name is already here. Rename it, then try again."


def _replace(db: Session, h: Highlight | None) -> None:
    """The interview may have been edited while its highlight sat in the bin: if the old offsets no longer hold the
    quote, move it to the one place its words are, else keep the quote unpinned (as versions._restore_transcript)."""
    from app import textmatch
    from app.importers.common import safe_ms
    if h is None or h.transcript_id is None or h.start_offset is None:
        return
    t = db.get(Transcript, h.transcript_id)
    if t.body[h.start_offset:h.end_offset] == h.text:
        return
    span = textmatch.find_span(t.body, h.text) if h.text.strip() else None
    if span is not None and textmatch.find_span(t.body[span[1]:], h.text) is None:
        h.start_offset, h.end_offset, h.text = span[0], span[1], t.body[span[0]:span[1]]
        h.start_ms = safe_ms(textmatch.ms_at_offset(t.segments, span[0])) if t.segments else h.start_ms
    else:
        h.start_offset = h.end_offset = None


def restore(db: Session, b: BinItem, *, request=None, actor: User | None = None) -> None:
    """Put an item back. Raises BinError (nothing changed) if it can't come back. The caller commits."""
    nested = db.begin_nested()
    try:
        back = put_back(db, b.snapshot, b.workspace_id)
    except Exception:
        nested.rollback()
        raise
    if not back:
        nested.rollback()
        raise BinError(_why_not(db, b))
    nested.commit()
    if b.kind == "highlight":
        _replace(db, db.get(Highlight, uuid.UUID(b.snapshot["root"][1])))
    audit.record(db, "bin.restored", request=request, actor=actor, workspace_id=b.workspace_id, target=b.title,
                 kind=b.kind)
    db.delete(b)
    db.flush()


def delete_forever(db: Session, b: BinItem, *, request=None, actor: User | None = None) -> None:
    audit.record(db, "bin.deleted_forever", request=request, actor=actor, workspace_id=b.workspace_id,
                 target=b.title, kind=b.kind)
    db.delete(b)
    db.flush()


def empty(db: Session, ws_id: uuid.UUID, *, request=None, actor: User | None = None) -> int:
    """Delete everything in a workspace's bin for good (owners only; the route checks)."""
    n = db.query(BinItem).filter(BinItem.workspace_id == ws_id).delete(synchronize_session=False)
    if n:
        audit.record(db, "bin.emptied", request=request, actor=actor, workspace_id=ws_id, items=n)
    return n


def purge_expired(db: Session) -> int:
    """Delete for good what has been in a bin longer than BIN_DAYS allowed when it went in."""
    gone = db.execute(text("DELETE FROM bin_items WHERE purge_after <= now() RETURNING workspace_id")).all()
    per_ws: dict = {}
    for (ws_id,) in gone:
        per_ws[ws_id] = per_ws.get(ws_id, 0) + 1
    for ws_id, n in per_ws.items():
        audit.record(db, "bin.expired", workspace_id=ws_id, items=n)
    return len(gone)


# --- the hourly clean-up in the server -----------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop(interval: float, first_delay: float) -> None:
    from app.db import SessionLocal
    if _stop.wait(first_delay):
        return
    while True:
        try:
            with SessionLocal() as db:
                if db.execute(text("SELECT pg_try_advisory_xact_lock(7201)")).scalar():
                    n = purge_expired(db)
                    db.commit()
                    if n:
                        log.info("Deleted %d item(s) from recycle bins for good", n)
        except Exception:  # keep trying next hour; the bin page purges too
            log.exception("recycle bin clean-up failed")
        if _stop.wait(interval):
            return


def start_background(interval: float = 3600, first_delay: float = 120) -> bool:
    global _thread
    if not enabled():
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(interval, first_delay), name="recycle-bin-purge", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=5)
        _thread = None

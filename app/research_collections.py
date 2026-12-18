"""Shared research collections (master plan step 59): a named set of highlights from any projects of a workspace
that the team keeps adding to, such as "Pricing objections" or "Quotes for the board deck".

Access, the same as the rest of the workspace:
- Everyone in the workspace reads its collections. Highlights in private projects the reader can't see are left
  out of what they see and of every count, so a collection never says that such a project exists.
- Editors and owners make collections and add highlights. Making, renaming and adding need the "collections" plan
  feature (Team and Business on the hosted service; every self-hosted server has it). Taking highlights out and
  deleting a collection never do, even in a read-only workspace, so a lapsed plan can always be tidied up.
- A collection holds pointers, not copies: deleting a highlight takes it out of its collections, and the recycle bin
  puts it back. Deleting a collection never deletes research.

Counts come from app/spread.py (highlights · interviews · participants), like every other place that counts evidence.
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app import auth, spread
from app.models import Collection, CollectionItem, Highlight, Project, Transcript, Workspace

FEATURE = "collections"
MAX_NAME = 120
MAX_DESCRIPTION = 2000
MAX_PER_WORKSPACE = 500
MAX_ITEMS = 5000        # highlights in one collection
MAX_ADD = 500           # highlights added in one request


class CollectionError(ValueError):
    """Something the person can fix; the message is for the page."""


def clean_name(name: str | None) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise CollectionError("Give the collection a name.")
    if len(name) > MAX_NAME:
        raise CollectionError(f"Keep the name under {MAX_NAME} characters.")
    return name


def clean_description(text: str | None) -> str | None:
    text = (text or "").strip()
    if len(text) > MAX_DESCRIPTION:
        raise CollectionError(f"Keep the description under {MAX_DESCRIPTION:,} characters.")
    return text or None


def by_name(db: Session, ws: Workspace, name: str) -> Collection | None:
    return db.scalar(select(Collection).where(Collection.workspace_id == ws.id,
                                              func.lower(Collection.name) == name.lower()))


def get(db: Session, ws: Workspace, collection_id: uuid.UUID) -> Collection | None:
    c = db.get(Collection, collection_id)
    return c if c is not None and c.workspace_id == ws.id else None


def create(db: Session, ws: Workspace, user_id: uuid.UUID | None, name: str,
           description: str | None = None) -> Collection:
    name = clean_name(name)
    description = clean_description(description)
    if by_name(db, ws, name) is not None:
        raise CollectionError(f"There is already a collection called {name}.")
    n = db.scalar(select(func.count()).select_from(Collection).where(Collection.workspace_id == ws.id))
    if n >= MAX_PER_WORKSPACE:
        raise CollectionError(f"A workspace can have up to {MAX_PER_WORKSPACE} collections. Delete one you no "
                              "longer use first.")
    c = Collection(workspace_id=ws.id, name=name, description=description, created_by=user_id)
    db.add(c)
    db.flush()
    return c


def rename(db: Session, ws: Workspace, c: Collection, name: str, description: str | None) -> bool:
    """Returns whether anything changed."""
    name, description = clean_name(name), clean_description(description)
    same = by_name(db, ws, name)
    if same is not None and same.id != c.id:
        raise CollectionError(f"There is already a collection called {name}.")
    if (name, description) == (c.name, c.description):
        return False
    c.name, c.description, c.updated_at = name, description, auth.now()
    return True


def _visible_highlights(db: Session, ws: Workspace, ids: Sequence[uuid.UUID],
                        hidden: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """The ids that are highlights of this workspace in projects the person can see."""
    if not ids:
        return []
    q = (select(Highlight.id).join(Project, Project.id == Highlight.project_id)
         .where(Highlight.id.in_(list(ids)), Project.workspace_id == ws.id))
    if hidden:
        q = q.where(Highlight.project_id.notin_(list(hidden)))
    return list(db.scalars(q))


def add(db: Session, ws: Workspace, c: Collection, highlight_ids: Sequence[uuid.UUID], user_id: uuid.UUID | None,
        hidden: Sequence[uuid.UUID] = ()) -> int:
    """Add highlights to ``c``; returns how many were new to it. Ids from another workspace, or from a project the
    person can't see, are refused as a whole (they would be a way to learn that a highlight exists)."""
    ids = list(dict.fromkeys(highlight_ids))
    if not ids:
        return 0
    if len(ids) > MAX_ADD:
        raise CollectionError(f"Add up to {MAX_ADD} highlights at a time.")
    ok = _visible_highlights(db, ws, ids, hidden)
    if len(ok) != len(ids):
        raise CollectionError("Some of those highlights aren't in this workspace, or you can't see them.")
    size = db.scalar(select(func.count()).select_from(CollectionItem).where(CollectionItem.collection_id == c.id))
    if size + len(ids) > MAX_ITEMS:
        raise CollectionError(f"A collection can hold up to {MAX_ITEMS:,} highlights.")
    res = db.execute(insert(CollectionItem)
                     .values([{"collection_id": c.id, "highlight_id": h, "added_by": user_id} for h in ids])
                     .on_conflict_do_nothing().returning(CollectionItem.highlight_id))
    added = len(res.all())
    if added:
        c.updated_at = auth.now()
    return added


def remove(db: Session, c: Collection, highlight_ids: Sequence[uuid.UUID]) -> int:
    ids = list(dict.fromkeys(highlight_ids))
    if not ids:
        return 0
    n = db.execute(delete(CollectionItem).where(CollectionItem.collection_id == c.id,
                                                CollectionItem.highlight_id.in_(ids))).rowcount
    if n:
        c.updated_at = auth.now()
    return n


@dataclass
class Summary:
    collection: Collection
    spread: spread.Spread
    projects: int


def _items_q(ids: Sequence[uuid.UUID], hidden: Sequence[uuid.UUID]):
    q = (select(Highlight).join(CollectionItem, CollectionItem.highlight_id == Highlight.id)
         .where(CollectionItem.collection_id.in_(list(ids))))
    if hidden:
        q = q.where(Highlight.project_id.notin_(list(hidden)))
    return q


def list_for(db: Session, ws: Workspace, hidden: Sequence[uuid.UUID] = ()) -> list[Summary]:
    """Every collection of the workspace, most recently changed first, counted from what this reader may see."""
    cols = list(db.scalars(select(Collection).where(Collection.workspace_id == ws.id)
                           .order_by(Collection.updated_at.desc(), Collection.created_at.desc())))
    if not cols:
        return []
    q = (select(CollectionItem.collection_id, *spread._COLUMNS, func.count(func.distinct(Highlight.project_id)))
         .join(Highlight, Highlight.id == CollectionItem.highlight_id)
         .outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
         .where(CollectionItem.collection_id.in_([c.id for c in cols])))
    if hidden:
        q = q.where(Highlight.project_id.notin_(list(hidden)))
    rows = {r[0]: r[1:] for r in db.execute(q.group_by(CollectionItem.collection_id)).all()}
    return [Summary(c, spread._row(rows[c.id][:-1]) if c.id in rows else spread.Spread(),
                    int(rows[c.id][-1]) if c.id in rows else 0) for c in cols]


@dataclass
class Group:
    project: Project
    items: list[tuple[Highlight, Transcript | None]] = field(default_factory=list)


def contents(db: Session, c: Collection, hidden: Sequence[uuid.UUID] = ()) -> tuple[list[Group], spread.Spread]:
    """The collection's highlights the reader may see, grouped by project (projects by name; newest added first)."""
    q = (_items_q([c.id], hidden).add_columns(CollectionItem.added_at)
         .options(selectinload(Highlight.tags)).order_by(CollectionItem.added_at.desc()))
    rows = db.execute(q).all()
    if not rows:
        return [], spread.Spread()
    hl = [h for h, _ in rows]
    tids = {h.transcript_id for h in hl if h.transcript_id}
    trs = {t.id: t for t in db.scalars(select(Transcript).where(Transcript.id.in_(tids)))} if tids else {}
    projects = {p.id: p for p in db.scalars(select(Project).where(Project.id.in_({h.project_id for h in hl})))}
    groups: dict[uuid.UUID, Group] = {}
    for h in hl:
        groups.setdefault(h.project_id, Group(projects[h.project_id])).items.append((h, trs.get(h.transcript_id)))
    sp = spread.from_interviews(((h.transcript_id, trs[h.transcript_id].participant if h.transcript_id in trs else None)
                                 for h in hl), highlights=len(hl),
                                unlinked=sum(1 for h in hl if h.transcript_id is None))
    return sorted(groups.values(), key=lambda g: (g.project.name.lower(), g.project.created_at)), sp


def of_highlight(db: Session, highlight_id: uuid.UUID) -> list[Collection]:
    """The collections one highlight is in, by name."""
    return list(db.scalars(select(Collection).join(CollectionItem, CollectionItem.collection_id == Collection.id)
                           .where(CollectionItem.highlight_id == highlight_id).order_by(func.lower(Collection.name))))


def names(db: Session, ws: Workspace) -> list[Collection]:
    return list(db.scalars(select(Collection).where(Collection.workspace_id == ws.id)
                           .order_by(func.lower(Collection.name))))


def item_ids(db: Session, c: Collection, hidden: Sequence[uuid.UUID] = ()) -> list[uuid.UUID]:
    return [h.id for h in db.scalars(_items_q([c.id], hidden).order_by(CollectionItem.added_at))]

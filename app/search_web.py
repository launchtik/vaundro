"""The search pages (`/w/{slug}/search`, `/p/{id}/search`) and saved searches.

The page sends everything in its query string, so any search, with its grouping and filters, is a link that can be
bookmarked or saved. `parse` reads that query; `search_view.search` answers it.

Query parameters (several values of one kind mean any of them):
- `q` the words (websearch syntax), `by` meaning (search by meaning, app/meaning.py; default words),
  `group` interview (default) | project | tag
- `only` highlights | transcripts (default both), `tag` and `project` ids, `participant` names, `interview` an
  interview's id, `from` / `to` interview dates (YYYY-MM-DD)

Saved searches (migration 0029) belong to one account in one workspace and nobody else sees them. Anyone who can
read a workspace can save searches in it, also on a plan that is read-only, because a saved search changes no
research. A saved search keeps only the query; ids in it are checked again each time it runs, so it can't reach a
project, tag or interview its owner can no longer see.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import meaning, search_view, services, usage
from app.api.deps import SessionDep
from app.models import Project, SavedSearch, Tag, Transcript, User, Workspace
from app.search_view import Filters, name_key
from app.web import WebUser, _back, _hidden, _project, _redirect, _render, _visible_tags, _ws

router = APIRouter(include_in_schema=False)

KEYS = ("q", "by", "group", "only", "project", "tag", "participant", "interview", "from", "to")
MULTI = {"project", "tag", "participant"}
MAX_SAVED = 50              # per person per workspace
MAX_INTERVIEW_CHOICES = 400  # the interview picker lists this many, newest first
NAME_MAX = 80


@dataclass
class Choices:
    """What the filters can be set to, for this reader in this scope."""
    projects: dict[uuid.UUID, str]
    tags: list[Tag]
    participants: list[tuple[str, str, int]]     # (key, name as first written, interviews)
    interviews: list[tuple[uuid.UUID, str, uuid.UUID]] = field(default_factory=list)  # (id, label, project id)


@dataclass
class Page:
    """The search page's query, with only values this reader may use."""
    q: str = ""
    by: str = ""                 # "" (words) | "meaning"
    group: str = "interview"
    filters: Filters = field(default_factory=Filters)
    pairs: list[tuple[str, str]] = field(default_factory=list)   # the query again, in a fixed order

    @property
    def any(self) -> bool:
        return bool(self.q or self.filters.active)

    def url(self, path: str, drop: tuple[str, str] | None = None, **change) -> str:
        """`path` with this query, less one (key, value) pair or with keys replaced."""
        pairs = [(k, v) for k, v in self.pairs if (k, v) != drop and k not in change]
        pairs += [(k, v) for k, v in change.items() if v]
        pairs.sort(key=lambda kv: KEYS.index(kv[0]))
        return path + ("?" + urlencode(pairs) if pairs else "")


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _values(source, key: str) -> list[str]:
    if hasattr(source, "getlist"):
        vals = source.getlist(key)
    else:
        vals = source.get(key) or []
        vals = [vals] if isinstance(vals, str) else list(vals)
    return [str(v).strip()[:200] for v in vals if str(v).strip()][:50]


def parse(source, choices: Choices, *, project_scope: bool) -> Page:
    """The page's query from request.query_params, a form, or a saved search's params ({key: [values]}).
    Unknown ids and names are dropped: they would otherwise filter everything out with no visible reason."""
    first = lambda k: (_values(source, k) or [""])[0]  # noqa: E731
    q = first("q")
    by = "meaning" if first("by") == "meaning" else ""
    group = first("group")
    if group not in search_view.GROUPINGS or (group == "project" and project_scope):
        group = "interview"
    only = first("only") if first("only") in ("highlights", "transcripts") else ""
    tag_ids = {t.id for t in choices.tags}
    tags = tuple(dict.fromkeys(t for t in map(_uuid, _values(source, "tag")) if t in tag_ids))
    projects = () if project_scope else tuple(dict.fromkeys(
        p for p in map(_uuid, _values(source, "project")) if p in choices.projects))
    known_people = {k for k, _, _ in choices.participants}
    people = tuple(dict.fromkeys(k for k in map(name_key, _values(source, "participant")) if k in known_people))
    interview = _uuid(first("interview"))
    if interview and interview not in {i for i, _, _ in choices.interviews}:
        interview = None
    d_from, d_to = _date(first("from")), _date(first("to"))
    if d_from and d_to and d_from > d_to:
        d_from, d_to = d_to, d_from
    f = Filters(projects=projects, tags=tags, participants=people, interview=interview, date_from=d_from,
                date_to=d_to, only=only)
    pairs = [("q", q)] if q else []
    if by:
        pairs.append(("by", by))
    if group != "interview":
        pairs.append(("group", group))
    if only:
        pairs.append(("only", only))
    pairs += [("project", str(p)) for p in projects] + [("tag", str(t)) for t in tags]
    pairs += [("participant", k) for k in people]
    if interview:
        pairs.append(("interview", str(interview)))
    if d_from:
        pairs.append(("from", d_from.isoformat()))
    if d_to:
        pairs.append(("to", d_to.isoformat()))
    return Page(q, by, group, f, pairs)


def _choices(db: Session, ws: Workspace, scope: Project | None, projects: dict, tags: list[Tag],
             wanted_interview: str = "") -> Choices:
    """``wanted_interview``: the interview the query asks for, added to the picker if it is older than the
    newest MAX_INTERVIEW_CHOICES (and only if this reader can see it)."""
    where = [Transcript.project_id == scope.id] if scope else [Transcript.project_id.in_(list(projects))]
    people: dict[str, list] = {}
    for name, n in db.execute(select(Transcript.participant, func.count()).where(*where, Transcript.participant.isnot(None))
                              .group_by(Transcript.participant).order_by(Transcript.participant)):
        key = name_key(name)
        if key:
            people.setdefault(key, [" ".join(name.split()), 0])[1] += n
    participants = sorted(((k, v[0], v[1]) for k, v in people.items()), key=lambda r: services.natural_key(r[1]))
    rows = db.execute(select(Transcript.id, Transcript.title, Transcript.participant, Transcript.interview_date,
                             Transcript.project_id).where(*where)
                      .order_by(Transcript.interview_date.desc().nulls_last(), func.lower(Transcript.title))
                      .limit(MAX_INTERVIEW_CHOICES)).all()
    wanted = _uuid(wanted_interview)
    if wanted and wanted not in {r[0] for r in rows}:
        rows += db.execute(select(Transcript.id, Transcript.title, Transcript.participant, Transcript.interview_date,
                                  Transcript.project_id).where(*where, Transcript.id == wanted)).all()
    interviews = []
    for tid, title, participant, when, pid in rows:
        person = " ".join((participant or "").split())
        bits = [person or title] + ([title] if person and person != title else [])
        if when:
            bits.append(when.isoformat())
        interviews.append((tid, " · ".join(bits), pid))
    return Choices(projects, tags, participants, interviews)


def _labels(page: Page, choices: Choices, path: str) -> list[tuple[str, str]]:
    """(words, link without it) for each filter in use, for the "Narrowed to" row."""
    tags = {str(t.id): t.name for t in choices.tags}
    people = {k: name for k, name, _ in choices.participants}
    interviews = {str(i): label for i, label, _ in choices.interviews}
    out = []
    for k, v in page.pairs:
        if k in ("q", "by", "group"):
            continue
        words = {"only": lambda: "Highlights only" if v == "highlights" else "Transcripts only",
                 "project": lambda: f"Project: {choices.projects.get(uuid.UUID(v), '')}",
                 "tag": lambda: f"Tag: {tags.get(v, '')}",
                 "participant": lambda: f"Participant: {people.get(v, v)}",
                 "interview": lambda: f"Interview: {interviews.get(v, '')}",
                 "from": lambda: f"From {date.fromisoformat(v).strftime('%b %-d, %Y')}",
                 "to": lambda: f"To {date.fromisoformat(v).strftime('%b %-d, %Y')}"}[k]()
        out.append((words, page.url(path, drop=(k, v))))
    return out


def _saved(db: Session, user: User, ws: Workspace, hidden: list[uuid.UUID]) -> list[SavedSearch]:
    q = select(SavedSearch).where(SavedSearch.user_id == user.id, SavedSearch.workspace_id == ws.id)
    if hidden:
        q = q.where(SavedSearch.project_id.is_(None) | SavedSearch.project_id.notin_(hidden))
    return list(db.scalars(q.order_by(func.lower(SavedSearch.name))))


def saved_href(ws: Workspace, s: SavedSearch) -> str:
    path = f"/p/{s.project_id}/search" if s.project_id else f"/w/{ws.slug}/search"
    pairs = [(k, v) for k in KEYS for v in _values(s.params or {}, k)]
    return path + ("?" + urlencode(pairs) if pairs else "")


def _default_name(page: Page, choices: Choices) -> str:
    if page.q:
        return page.q[:NAME_MAX]
    words = [w for w, _ in _labels(page, choices, "")]
    return (", ".join(words) or "Search")[:NAME_MAX]


def _search_page(request: Request, db: Session, ws: Workspace, scope: Project | None, projects: dict,
                 hidden: list[uuid.UUID], tags: list[Tag]) -> HTMLResponse:
    path = f"/p/{scope.id}/search" if scope else f"/w/{ws.slug}/search"
    choices = _choices(db, ws, scope, projects, tags, request.query_params.get("interview", ""))
    page = parse(request.query_params, choices, project_scope=scope is not None)
    if page.by == "meaning":
        results = search_view.search_meaning(db, ws, page.q, project_id=scope.id if scope else None, hidden=hidden,
                                             filters=page.filters, group_by=page.group, project_names=projects)
    else:
        if scope:
            results = search_view.search(db, page.q, project_id=scope.id, filters=page.filters, group_by=page.group,
                                         project_names=projects)
        else:
            results = search_view.search(db, page.q, workspace_id=ws.id, hidden=hidden, filters=page.filters,
                                         group_by=page.group, project_names=projects)
        results.meaning = meaning.status(db, ws, [scope.id] if scope else None)  # to offer search by meaning
    if page.any:
        usage.record("search", ws.id)  # that a search ran; never what was searched
    saved = _saved(db, request.state.user, ws, hidden)
    here = page.url(path)
    current = next((s for s in saved if saved_href(ws, s) == here), None)
    clear = Page(page.q, page.by, page.group, Filters(),
                 [kv for kv in page.pairs if kv[0] in ("q", "by", "group")]).url(path)
    group_links = [(g, words, page.url(path, group=None if g == "interview" else g))
                   for g, words in (("interview", "Interview"), ("project", "Project"), ("tag", "Tag"))
                   if not (g == "project" and scope)]
    return _render(request, "search.html", ws=ws, project=scope, q=page.q, page=page, path=path, results=results,
                   here=here, clear_href=clear, group_links=group_links,
                   projects=projects, tags=tags, choices=choices, narrowed=_labels(page, choices, path),
                   saved=[(s, saved_href(ws, s)) for s in saved], current_saved=current,
                   default_name=_default_name(page, choices), max_saved=MAX_SAVED,
                   tag_id=page.filters.tags[0] if page.filters.tags else None)


@router.get("/w/{slug}/search", response_class=HTMLResponse)
def workspace_search(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    hidden = _hidden(request, db, ws)
    projects = {pid: name for pid, name in db.execute(
        select(Project.id, Project.name).where(Project.workspace_id == ws.id, Project.id.notin_(hidden))
        .order_by(func.lower(Project.name)))}
    tags = _visible_tags(request, db, ws, select(Tag).where(Tag.workspace_id == ws.id))
    return _search_page(request, db, ws, None, projects, hidden, tags)


@router.get("/p/{project_id}/search", response_class=HTMLResponse)
def project_search(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    return _search_page(request, db, ws, p, {p.id: p.name}, _hidden(request, db, ws),
                        services.tags_for_project(db, p))


# --- saved searches ---------------------------------------------------------------

@router.post("/w/{slug}/saved-searches")
async def save_search(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    hidden = _hidden(request, db, ws)
    form = await request.form()
    scope = None
    scope_id = _uuid(str(form.get("scope") or ""))
    if scope_id:
        scope = db.get(Project, scope_id)
        if scope is None or scope.workspace_id != ws.id or scope.id in hidden:
            raise HTTPException(404, "project not found")
    if scope:
        projects, tags = {scope.id: scope.name}, services.tags_for_project(db, scope)
    else:
        projects = {pid: name for pid, name in db.execute(
            select(Project.id, Project.name).where(Project.workspace_id == ws.id, Project.id.notin_(hidden)))}
        tags = _visible_tags(request, db, ws, select(Tag).where(Tag.workspace_id == ws.id))
    choices = _choices(db, ws, scope, projects, tags, str(form.get("interview") or ""))
    page = parse(form, choices, project_scope=scope is not None)
    path = f"/p/{scope.id}/search" if scope else f"/w/{ws.slug}/search"
    if not page.any:
        return _redirect(path, "Nothing to save yet: search for some words or set a filter first.")
    name = " ".join(str(form.get("name") or "").split())[:NAME_MAX] or _default_name(page, choices)
    params: dict[str, list[str]] = {}
    for k, v in page.pairs:
        params.setdefault(k, []).append(v)
    row = db.scalar(select(SavedSearch).where(SavedSearch.user_id == user.id, SavedSearch.workspace_id == ws.id,
                                              func.lower(SavedSearch.name) == name.lower()))
    if row is None:
        n = db.scalar(select(func.count()).select_from(SavedSearch)
                      .where(SavedSearch.user_id == user.id, SavedSearch.workspace_id == ws.id))
        if n >= MAX_SAVED:
            return _redirect(page.url(path), f"Not saved: you have {MAX_SAVED} saved searches here, the most there "
                                             "can be. Delete one you no longer use, then save again.")
        row = SavedSearch(user_id=user.id, workspace_id=ws.id, name=name)
        db.add(row)
        msg = f"Saved “{name}”. It’s under Saved searches on this page."
    else:
        msg = f"Updated your saved search “{row.name}” to this search."
    row.params, row.project_id = params, scope.id if scope else None
    try:
        db.commit()
    except IntegrityError:  # the same name saved in another tab a moment ago
        db.rollback()
        return _redirect(page.url(path), "Not saved: that name was just used in another tab. Try again.")
    return _redirect(saved_href(ws, row), msg)


@router.post("/w/{slug}/saved-searches/{search_id}/delete")
def delete_saved_search(slug: str, search_id: uuid.UUID, request: Request, user: User = WebUser,
                        db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    row = db.get(SavedSearch, search_id)
    if row is None or row.user_id != user.id or row.workspace_id != ws.id:
        raise HTTPException(404, "saved search not found")
    name = row.name
    db.delete(row)
    db.commit()
    return _redirect(_back(request, f"/w/{ws.slug}/search"), f"Deleted the saved search “{name}”.")

"""Server-rendered web UI.

Why server-rendered: Vaundro is meant to be self-hosted from one container and
maintained a few hours a week, so the UI uses Jinja templates, plain HTML forms
and one small script for selecting highlight text. No build step, no Node, and
every page works with the same services the JSON API uses.
"""
import base64
import re
import uuid
from urllib.parse import urlencode
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.importers.common import clean_text
from app import meaning, textmatch
from app import imports as import_batches
from app import (access_log, audit, auth, billing, citations, comments, onboarding, recording, recycle_bin, search_view, services,
                 spread, terms, usage)
from app.ai import analysis, team
from app.ai import settings as ai_settings
from app import help as help_topics
from app.ai.providers import AIError
from app.api.deps import SessionDep
from app import demo_mode, flash, shortcuts
from app.config import get_settings
from app.importers.dovetail_csv import FIELDS, CsvImportError, import_dovetail_csv
from app.importers.dovetail_csv import read_csv as read_dovetail_csv
from app.models import AIResult, Highlight, HighlightTag, ImportBatch, Project, ProjectMember, Tag, Transcript, User, Workspace, WorkspaceMember
from app.billing import usage as plan_usage
from app.transcription import correct
from app.transcription import jobs as transcription_jobs
from app.transcription.build import to_check
from app.transcription.marks import transcription_marks

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(__import__("pathlib").Path(__file__).parent / "templates"))
templates.env.globals["app_name"] = get_settings().app_name


_STATIC = __import__("pathlib").Path(__file__).parent / "static"
_asset_versions: dict[str, str] = {}


def asset(path: str) -> str:
    """Address of a file in app/static with a short hash of its contents, so a browser or a caching proxy
    (Cloudflare in front of the hosted app) fetches the new file after every deploy instead of an old copy."""
    if path not in _asset_versions:
        try:
            _asset_versions[path] = __import__("hashlib").sha1((_STATIC / path).read_bytes()).hexdigest()[:10]
        except OSError:
            _asset_versions[path] = ""
    v = _asset_versions[path]
    return f"/static/{path}?v={v}" if v else f"/static/{path}"


templates.env.globals["asset"] = asset


def fmt_ms(ms: int | None) -> str:
    if ms is None:
        return ""
    s = max(ms, 0) // 1000
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


templates.env.filters["ms"] = fmt_ms
templates.env.globals["play_link"] = recording.play_link
# "Team plan" / "Business plan": the cheapest hosted plan with a feature, for _plan_note.html.
templates.env.globals["plan_names"] = lambda feature: f"{billing.cheapest_plan_with(feature).name} plan"
templates.env.globals["host_label"] = recording.host_label
templates.env.globals["shortcut_groups"] = shortcuts.GROUPS  # the keyboard shortcuts sheet (base.html, help.html)
templates.env.globals["recording_help"] = help_topics.for_transcription  # a failed recording's fixes


def _redirect(url: str, msg: str | None = None, help: str | None = None, undo: tuple | None = None) -> RedirectResponse:
    """`help` names a topic in app/help.py; the next page shows its fixes under the notice. `undo` is
    (workspace slug, the BinItem a delete made): the notice gets an Undo button that restores it."""
    if msg:
        url, _, frag = url.partition("#")
        extra = f"&help={help}" if help_topics.topic(help) else ""
        if undo and undo[1] is not None:
            extra += "&" + flash.undo_query(undo[0], undo[1].id)
        url += ("&" if "?" in url else "?") + flash.query(msg) + extra + (f"#{frag}" if frag else "")
    return RedirectResponse(url, status_code=303)


def _bin_note() -> str:
    """Added to the notice after a delete, so people know it can come back."""
    if not recycle_bin.enabled():
        return ""
    n = recycle_bin.days()
    return f" You can restore it from the recycle bin for {n} day{'s' if n != 1 else ''}."


def _bin_confirm(rest: str = "") -> str:
    """The second line of a delete confirmation: where the item goes, then ``rest``."""
    first = (f"It stays in the recycle bin for {recycle_bin.days()} day{'s' if recycle_bin.days() != 1 else ''}."
             if recycle_bin.enabled() else "This cannot be undone.")
    return f"{first} {rest}".strip()


templates.env.globals["bin_confirm"] = _bin_confirm


def _backup_note() -> str:
    """When deleted data is gone from this server's own nightly backups too (master plan step 28). Empty when the
    server makes no backups of its own (app/backups.py): Vaundro can't know about backups made some other way."""
    from app import backups
    s = get_settings()
    if not backups.enabled(s):
        return ""
    n = s.backup_keep_days
    return (f"This server's nightly backups keep each copy for {n} day{'s' if n != 1 else ''}, so what you delete "
            f"is gone from them too {n} day{'s' if n != 1 else ''} later.")


templates.env.globals["backup_note"] = _backup_note


def _back(request: Request, fallback: str) -> str:
    nxt = request.query_params.get("next") or ""
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else fallback


def _render(request: Request, name: str, /, status_code: int = 200, **ctx) -> HTMLResponse:
    # `name` is positional-only so a page can still have a `name` in its context (the setup form).
    ctx.setdefault("msg", flash.read(request))  # only notices this server signed; see app/flash.py
    # The fixes for an error, under its notice (app/help.py). Only with a signed notice, never on its own.
    ctx.setdefault("help_topic", help_topics.topic(request.query_params.get("help")) if ctx["msg"] else None)
    ctx.setdefault("undo", flash.undo(request) if ctx["msg"] else None)  # Undo after a delete, put back from the bin
    user = getattr(request.state, "user", None)
    role = getattr(request.state, "role", None)
    ctx.setdefault("user", user)
    plan_state = getattr(request.state, "plan_state", None)
    ctx.update(role=role, can_edit=auth.has_role(role, "editor") and (plan_state is None or plan_state.writable),
               is_owner=auth.has_role(role, "owner"), plan_state=plan_state)
    s = get_settings()
    ctx.update(demo=s.demo_mode, demo_ttl_hours=s.demo_ttl_hours, usage_on=usage.enabled(), staging=s.staging)
    from app import ops
    ctx.setdefault("operator", ops.is_operator(user, s))
    ctx.setdefault("nav_projects", getattr(request.state, "nav_projects", None) or [])
    ctx.setdefault("inbox_unread", getattr(request.state, "inbox_unread", 0))
    ctx.setdefault("support_waiting", getattr(request.state, "support_waiting", 0))
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def render_not_found(request: Request) -> HTMLResponse:
    return _render(request, "not_found.html", status_code=404)


_ERROR_HEADINGS = {403: "You can't open this", 405: "This page can't be opened that way"}


def render_error(request: Request, status_code: int, detail) -> HTMLResponse:
    """A browser gets a page for errors, not the API's {"detail": ...} answer."""
    if isinstance(detail, str) and detail:
        message = detail[0].upper() + detail[1:] + ("" if detail.endswith(".") else ".")
    else:
        message = "Something in the request was missing or not valid. Go back and try again."
    return _render(request, "error.html", status_code=status_code,
                   heading=_ERROR_HEADINGS.get(status_code, "That didn't work"), message=message)


# --- who is asking ----------------------------------------------------------------------

class LoginRequired(Exception):
    """Raised by web routes when nobody is signed in; main.py turns it into a redirect."""


class EmailNotConfirmed(Exception):
    """Raised by web routes for an account from open sign-up that hasn't confirmed its address yet
    (app/mail.py); main.py sends it to /confirm-email."""


class TermsNotAccepted(Exception):
    """Raised by web routes for an account that hasn't agreed to the current terms (app/terms.py);
    main.py sends it to /terms/accept."""


def web_user(request: Request, db: Session = SessionDep) -> User:
    """Web pages and forms act only for a browser session. API tokens (even valid ones) are
    for /api/v1 and MCP: a read token must never reach a web form that writes."""
    if auth.bearer(request) is not None:
        request.state.user, request.state.token_scope = None, None
        raise LoginRequired()
    user = auth.resolve(request, db)
    if user is None:
        raise LoginRequired()
    if auth.must_confirm_email(user):
        raise EmailNotConfirmed()
    if terms.must_accept(user):
        raise TermsNotAccepted()
    from app import comments
    request.state.inbox_unread = comments.unread_count(db, user)
    from app import support
    request.state.support_waiting = support.waiting_count(db, user)
    db.info["actor_id"] = user.id  # who saved a report or decision version (app/versions.py)
    return user


WebUser = Depends(web_user)


def _ws(request: Request, db: Session, slug: str, need: str = "viewer") -> Workspace:
    ws = db.scalar(select(Workspace).where(Workspace.slug == slug))
    if ws is None:
        raise HTTPException(404, "workspace not found")
    request.state.role = auth.check_role(db, request.state.user, ws.id, need)
    _plan(request, db, ws, need)
    _nav(request, db, ws)
    return ws


def _project(request: Request, db: Session, project_id: uuid.UUID, need: str = "viewer") -> tuple[Project, Workspace]:
    p, request.state.role = auth.project_workspace_role(db, request.state.user, project_id, need,
                                                        auth.area_for(request.url.path, request.method))
    ws = db.get(Workspace, p.workspace_id)
    _plan(request, db, ws, need)
    _nav(request, db, ws)
    return p, ws


def _hidden(request: Request, db: Session, ws: Workspace) -> list[uuid.UUID]:
    """Private projects in ``ws`` that this reader may not see (auth.hidden_project_ids), once per request."""
    cache = getattr(request.state, "hidden_projects", None)
    if cache is None or cache[0] != ws.id:
        cache = (ws.id, auth.hidden_project_ids(db, request.state.user, [ws.id]))
        request.state.hidden_projects = cache
    return cache[1]


def _visible_tags(request: Request, db: Session, ws: Workspace, q) -> list[Tag]:
    """Tags of ``q`` (a select of Tag), less the project tags of projects this reader may not see."""
    hidden = _hidden(request, db, ws)
    if hidden:
        q = q.where(Tag.project_id.is_(None) | Tag.project_id.notin_(hidden))
    return services.sort_tags(db.scalars(q).all())


def _nav(request: Request, db: Session, ws: Workspace) -> None:
    """The workspace's projects for the sidebar, by name. Only called once the member's role is checked."""
    request.state.nav_projects = db.execute(
        select(Project.id, Project.name, Project.private)
        .where(Project.workspace_id == ws.id, Project.id.notin_(_hidden(request, db, ws)))
        .order_by(func.lower(Project.name), Project.created_at)
    ).all()


def _plan(request: Request, db: Session, ws: Workspace, need: str) -> None:
    """Hosted plans only: note the workspace's plan for the page, and refuse research changes when it is
    read-only. Owner pages (members, billing, settings, delete) need "owner" and are never refused."""
    if not billing.enabled():
        return
    request.state.plan_state = st = billing.state(db, ws)
    if need == "editor":
        billing.check_writable(db, ws, st)


def _uuid(value: str) -> uuid.UUID:
    """An id sent in a form or JSON body; a malformed one is a 422, never a 500."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "that id is not valid")


def _text_list(value) -> list[str]:
    """A JSON field that should be a list of strings (a single string is not split into letters)."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, (str, int)) for x in value):
        raise HTTPException(422, "expected a list")
    return [str(x) for x in value]


def _slugify(db: Session, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or "workspace"
    slug, n = base, 2
    while db.scalar(select(Workspace.id).where(Workspace.slug == slug)):
        slug, n = f"{base}-{n}", n + 1
    return slug


# --- long lists -------------------------------------------------------------------
# Highlights and transcripts come 100 to a page. "Show more" is a plain link to the next page (?page=N, with the
# page's filters kept), so it works without a script; more.js loads that page and adds its items in place.

PAGE_SIZE = 100


def _page_of(request: Request, total: int, per: int = PAGE_SIZE) -> int:
    """The page asked for in the address (1 if none or not a number), at most the last page."""
    raw = request.query_params.get("page") or ""
    page = int(raw) if raw.isdigit() and len(raw) < 7 else 1
    return max(1, min(page, -(-total // per) or 1))


def _pager(request: Request, page: int, total: int, shown: int, per: int = PAGE_SIZE) -> dict:
    """What the page says about where it is in a long list, and the links to the next and the first page."""
    keep = [(k, v) for k, v in request.query_params.multi_items() if k not in ("page", "msg", "ms")]
    def href(n: int) -> str:
        q = urlencode(keep + ([("page", str(n))] if n > 1 else []))
        return request.url.path + ("?" + q if q else "")
    first = (page - 1) * per + 1 if shown else 0
    return {"page": page, "per": per, "total": total, "first": first, "last": first + shown - 1 if shown else 0,
            "next": href(page + 1) if page * per < total else None, "newest": href(1) if page > 1 else None}


def _paged(db: Session, q, page: int, per: int = PAGE_SIZE) -> list:
    return db.scalars(q.limit(per).offset((page - 1) * per)).all()


# --- workspaces ------------------------------------------------------------------

@router.get("/", response_class=HTMLResponse)
def index(request: Request, user: User = WebUser, db: Session = SessionDep):
    memberships = auth.workspaces_for(db, user)
    closed = auth.closed_workspaces_for(db, user)  # their owners require two-factor sign-in, which this user lacks
    if len(memberships) == 1 and not closed and not request.query_params.get("all"):
        return _redirect(f"/w/{memberships[0][0].slug}")
    return _render(request, "index.html", memberships=memberships, closed=closed,
                   overview=_workspace_overview(db, [w.id for w, _ in memberships],
                                                auth.hidden_project_ids(db, user, [w.id for w, _ in memberships])))


def _ago(when: datetime | None) -> str:
    if when is None:
        return ""
    days = (datetime.now(timezone.utc).date() - when.astimezone(timezone.utc).date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{days // 7} weeks ago"
    return when.strftime("%-d %b %Y")


templates.env.filters["ago"] = _ago


def _workspace_overview(db: Session, ws_ids: list[uuid.UUID], hidden: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """What the workspaces page shows about each workspace. A team has only a few, so a handful of grouped
    queries covers all of them. ``hidden``: private projects the reader may not see, left out of everything."""
    if not ws_ids:
        return {}
    out = {i: {"projects": 0, "transcripts": 0, "highlights": 0, "tags": 0, "recent": [], "top_tags": [],
               "members": [], "last": None} for i in ws_ids}

    def later(i, when):
        if when is not None and (out[i]["last"] is None or when > out[i]["last"]):
            out[i]["last"] = when

    for p in db.scalars(select(Project).where(Project.workspace_id.in_(ws_ids), Project.id.notin_(hidden))
                        .order_by(Project.updated_at.desc())):
        o = out[p.workspace_id]
        o["projects"] += 1
        if len(o["recent"]) < 3:
            o["recent"].append(p)
        later(p.workspace_id, p.updated_at)
    for model, key in ((Transcript, "transcripts"), (Highlight, "highlights")):
        rows = db.execute(select(Project.workspace_id, func.count(), func.max(model.created_at))
                          .join(Project, Project.id == model.project_id)
                          .where(Project.workspace_id.in_(ws_ids), Project.id.notin_(hidden))
                          .group_by(Project.workspace_id))
        for i, n, last in rows:
            out[i][key] = n
            later(i, last)
    for i, n in db.execute(select(Tag.workspace_id, func.count())
                           .where(Tag.workspace_id.in_(ws_ids), Tag.project_id.is_(None) | Tag.project_id.notin_(hidden))
                           .group_by(Tag.workspace_id)):
        out[i]["tags"] = n
    for i in ws_ids:
        counts = services.tag_counts(db, i, hidden=hidden)
        top = sorted(((n, t) for t, n in counts.items() if n), key=lambda x: -x[0])[:5]
        tags = {t.id: t for t in db.scalars(select(Tag).where(Tag.id.in_([t for _, t in top])))} if top else {}
        out[i]["top_tags"] = [(tags[t], n) for n, t in top if t in tags]
    for m in db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id.in_(ws_ids))
                        .order_by(WorkspaceMember.created_at)):
        out[m.workspace_id]["members"].append(m)
    return out


@router.post("/workspaces")
def create_workspace(request: Request, name: str = Form(...), user: User = WebUser, db: Session = SessionDep):
    name = name.strip()
    if not name:
        return _redirect("/?all=1", "Give the workspace a name.")
    for attempt in range(5):  # two posts at once can pick the same free slug; the unique index decides
        ws = Workspace(name=name[:200], slug=_slugify(db, name))
        try:
            with db.begin_nested():
                db.add(ws)
                db.flush()
            break
        except IntegrityError:
            if attempt == 4:
                raise
    billing.claim_trial(ws, user)
    auth.add_member(db, ws.id, user.id, "owner")
    audit.record(db, "workspace.created", request=request, actor=user, workspace_id=ws.id, target=ws.name)
    db.commit()
    if billing.enabled() and not billing.state(db, ws).writable:  # hosted, no trial: pick a plan first
        return _redirect(f"/w/{ws.slug}/billing")
    return _redirect(f"/w/{ws.slug}")


@router.get("/w/{slug}", response_class=HTMLResponse)
def workspace(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Home: a card per project (its tags, counts and newest highlight, latest activity first), and beside them
    the inbox, a question box and the workspace's most used tags."""
    ws = _ws(request, db, slug, "viewer")
    hidden = _hidden(request, db, ws)
    projects = db.scalars(select(Project).where(Project.workspace_id == ws.id, Project.id.notin_(hidden))
                          .order_by(Project.created_at.desc())).all()
    pids = [p.id for p in projects]
    t_rows = db.execute(select(Transcript.project_id, func.count(), func.max(Transcript.created_at))
                        .where(Transcript.project_id.in_(pids)).group_by(Transcript.project_id)).all()
    t_counts = {pid: n for pid, n, _ in t_rows}
    # The newest highlight in each project, with who said it, for the quote on its card.
    newest = {h.project_id: (h, who) for h, who in db.execute(
        select(Highlight, Transcript.participant).outerjoin(Transcript, Transcript.id == Highlight.transcript_id)
        .where(Highlight.project_id.in_(pids)).distinct(Highlight.project_id)
        .order_by(Highlight.project_id, Highlight.created_at.desc()))}
    latest = {p.id: max([p.created_at] + [w for pid, _, w in t_rows if pid == p.id and w]
                        + ([newest[p.id][0].created_at] if p.id in newest else [])) for p in projects}
    projects = sorted(projects, key=lambda p: latest[p.id], reverse=True)
    tags = {t.id: t for t in _visible_tags(request, db, ws, select(Tag).where(Tag.workspace_id == ws.id))}
    # Each project's three most used tags (only their colours and names show, not counts).
    used: dict[uuid.UUID, list[tuple[int, Tag]]] = {}
    for pid, tid, n in db.execute(select(Highlight.project_id, HighlightTag.tag_id, func.count())
                                  .join(HighlightTag, HighlightTag.highlight_id == Highlight.id)
                                  .where(Highlight.project_id.in_(pids))
                                  .group_by(Highlight.project_id, HighlightTag.tag_id)):
        if tid in tags:
            used.setdefault(pid, []).append((n, tags[tid]))
    top = {pid: [t for _, t in sorted(rows, key=lambda r: (-r[0], r[1].name.lower()))[:3]] for pid, rows in used.items()}
    spreads = {p.id: spread.of_query(db, select(Highlight).where(Highlight.project_id == p.id)) for p in projects}
    tag_spread = spread.by_tag(db, ws.id, hidden=hidden)
    top_tags = sorted((t for t in tags.values() if tag_spread.get(t.id) and tag_spread[t.id].highlights),
                      key=lambda t: (-tag_spread[t.id].highlights, t.name.lower()))[:8]
    return _render(request, "workspace.html", ws=ws, projects=projects, t_counts=t_counts, spreads=spreads,
                   newest=newest, latest=latest, top=top, top_tags=top_tags, tag_counts=tag_spread,
                   inbox=comments.inbox(db, user)[0][:3])


@router.get("/w/{slug}/tools", response_class=HTMLResponse)
def workspace_tools(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """All tools: everything about the workspace beyond its projects, and the full list of its tags."""
    ws = _ws(request, db, slug, "viewer")
    hidden = _hidden(request, db, ws)
    projects = db.scalars(select(Project).where(Project.workspace_id == ws.id, Project.id.notin_(hidden))
                          .order_by(Project.created_at.desc())).all()
    tags = _visible_tags(request, db, ws, select(Tag).where(Tag.workspace_id == ws.id))
    by_project: dict[uuid.UUID, list[Tag]] = {}
    for t in tags:
        if t.project_id is not None:
            by_project.setdefault(t.project_id, []).append(t)
    return _render(request, "tools.html", ws=ws, projects=projects, shared_tags=[t for t in tags if t.project_id is None],
                   project_tags=by_project, tag_counts=spread.by_tag(db, ws.id, hidden=hidden))


@router.get("/w/{slug}/highlights", response_class=HTMLResponse)
def workspace_highlights(slug: str, request: Request, tag: str = "", user: User = WebUser, db: Session = SessionDep):
    """Highlights across every project in the workspace, for a shared tag."""
    ws = _ws(request, db, slug, "viewer")
    try:
        tag_id = uuid.UUID(tag) if tag else None
    except ValueError:
        raise HTTPException(404)
    current = db.get(Tag, tag_id) if tag_id else None
    hidden = _hidden(request, db, ws)
    if tag_id and (current is None or current.workspace_id != ws.id or current.project_id in hidden):
        raise HTTPException(404)
    q = select(Highlight).join(Project).where(Project.workspace_id == ws.id, Project.id.notin_(hidden))
    if tag_id:
        q = q.where(Highlight.tags.any(Tag.id == tag_id))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    page = _page_of(request, total)
    items = _paged(db, q.order_by(Highlight.created_at.desc(), Highlight.id.desc()), page)
    projects = dict(db.execute(select(Project.id, Project.name).where(Project.workspace_id == ws.id,
                                                                      Project.id.notin_(hidden))).all())
    rows = db.execute(select(Transcript.id, Transcript.title, Transcript.recording_url).join(Project)
                      .where(Project.workspace_id == ws.id, Project.id.notin_(hidden))).all()
    titles, recordings = {r.id: r.title for r in rows}, {r.id: r.recording_url for r in rows if r.recording_url}
    shared = services.sort_tags(db.scalars(select(Tag).where(Tag.workspace_id == ws.id, Tag.project_id.is_(None))).all())
    from app import collections_web
    return _render(request, "ws_highlights.html", ws=ws, items=items, total=total, titles=titles, recordings=recordings,
                   filtered=spread.of_query(db, q) if tag_id else None,
                   project_names=projects, pager=_pager(request, page, total, len(items)),
                   tags=shared, current=current, tag_id=tag_id, tag_counts=spread.by_tag(db, ws.id, hidden=hidden),
                   collect=collections_web.picker(request, db, ws) if tag_id else None)


@router.post("/w/{slug}/projects")
def create_project(request: Request, slug: str, name: str = Form(...), description: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    if not name.strip():
        return _redirect(f"/w/{slug}", "Give the project a name.")
    p = Project(workspace_id=ws.id, name=name.strip()[:200], description=description.strip() or None)
    db.add(p)
    db.commit()
    return _redirect(f"/p/{p.id}")


SAMPLE_DIR = __import__("pathlib").Path(__file__).resolve().parent.parent / "examples" / "sample-interviews"
SAMPLE_NAME = "Sample study: invoicing interviews"
templates.env.globals["sample_name"] = SAMPLE_NAME
SAMPLE_DESCRIPTION = ("Six made-up interviews with small-business owners about invoicing, to try Vaundro on. "
                      "Delete the project when you're done.")


@router.post("/w/{slug}/sample-project")
def sample_project(request: Request, slug: str, user: User = WebUser, db: Session = SessionDep):
    """First run: a project with the six sample interviews (examples/sample-interviews), transcripts only, so a new
    team can try highlighting before it has interviews of its own. Pressed twice, it opens the one already made."""
    ws = _ws(request, db, slug, "editor")
    hidden = _hidden(request, db, ws)
    existing = db.scalar(select(Project).where(Project.workspace_id == ws.id, Project.name == SAMPLE_NAME,
                                               Project.id.notin_(hidden)).order_by(Project.created_at).limit(1))
    onboarding.note_sample(db, ws.id)
    if existing is not None:
        db.commit()
        return _redirect(f"/p/{existing.id}")
    p = Project(workspace_id=ws.id, name=SAMPLE_NAME, description=SAMPLE_DESCRIPTION)
    db.add(p)
    db.flush()
    from app.importers.transcripts import SUPPORTED_EXTENSIONS
    with onboarding.loading_sample(db):  # these six don't count as the team's own first interview
        for f in sorted(SAMPLE_DIR.iterdir()):
            if f.suffix.lower() in SUPPORTED_EXTENSIONS and f.suffix.lower() not in (".csv", ".json") \
                    and f.name.lower() != "readme.md":
                services.transcript_from_upload(db, p, f.name, f.read_bytes())
        db.commit()
    return _redirect(f"/p/{p.id}", "Six sample interviews are in. Open one and select a passage to highlight it.")


@router.post("/w/{slug}/tags")
def create_tag(slug: str, request: Request, name: str = Form(...), color: str = Form(""),
               project_id: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    back = _back(request, f"/w/{slug}")
    pid = _uuid(project_id) if project_id else None
    if pid and ((p := db.get(Project, pid)) is None or p.workspace_id != ws.id or pid in _hidden(request, db, ws)):
        raise HTTPException(422, "project is not in this workspace")
    auth.need_tag_role(auth.tag_role(db, user, pid, request.state.role), "editor")
    if not name.strip():
        return _redirect(back, "Give the tag a name.")
    db.add(Tag(workspace_id=ws.id, project_id=pid, name=name.strip()[:120],
               color=color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else None))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _redirect(back, f"A tag called “{name.strip()}” already exists there.")
    return _redirect(back)


def _tag(request: Request, db: Session, ws: Workspace, tag_id: uuid.UUID, need: str = "viewer") -> Tag:
    tag = db.get(Tag, tag_id)
    if tag is None or tag.workspace_id != ws.id or (tag.project_id and tag.project_id in _hidden(request, db, ws)):
        raise HTTPException(404, "tag not found")
    request.state.role = auth.tag_role(db, request.state.user, tag.project_id, request.state.role)
    auth.need_tag_role(request.state.role, need)
    return tag


DEFAULT_TAG_COLOR = "#1a43d4"  # the theme's cobalt (theme.css --accent), which a tag with no colour of its own follows
templates.env.globals["default_tag_color"] = DEFAULT_TAG_COLOR
# The colours Edit tags offers. Each reads on the light and the dark theme: a chip writes in 80% of the colour mixed
# with the text colour, which is at least 4.5:1 on both cards.
TAG_COLORS = [("#e03131", "Red"), ("#d9480f", "Orange"), ("#a16207", "Ochre"), ("#15803d", "Green"), ("#0d7f74", "Teal"),
              ("#1c7ed6", "Sky blue"), ("#7950f2", "Violet"), ("#ae3ec9", "Purple"), ("#d6336c", "Pink"), ("#64748b", "Slate")]
templates.env.globals["tag_colors"] = TAG_COLORS


@router.post("/w/{slug}/tags/{tag_id}/edit")
def edit_tag(slug: str, tag_id: uuid.UUID, request: Request, name: str = Form(...), color: str = Form(""),
             user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    tag = _tag(request, db, ws, tag_id, "editor")
    back = _back(request, f"/w/{slug}")
    if name.strip():
        tag.name = name.strip()[:120]
    # "default" takes the tag's own colour off, so it follows the theme again (the lighter cobalt in dark mode).
    # An older colour well always sent a colour, showing the theme's cobalt for a tag without one: saving that
    # unchanged must not pin the tag to it. No colour sent leaves it as it is.
    if color == "default":
        tag.color = None
    elif re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") and not (tag.color is None and color.lower() == DEFAULT_TAG_COLOR):
        tag.color = color
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _redirect(back, "Another tag in that scope already has this name.")
    return _redirect(back)


@router.post("/p/{project_id}/tags")
async def save_tags(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Edit tags on a project page: every row's name and colour, saved together. When a row can't be saved, none is,
    and the page comes back with each problem next to its row and everything as it was typed."""
    p, ws = _project(request, db, project_id, "editor")
    form = await request.form()
    ids, names = form.getlist("tag_id"), form.getlist("name")
    if len(ids) != len(names):
        raise HTTPException(422, "each tag needs its id and name")
    # Each row's colour is a radio group of its own ("color-<id>"); "default" follows the theme, none sent keeps it.
    colors = [str(form.get(f"color-{raw}", "")) for raw in ids]
    by_id = {t.id: t for t in services.tags_for_project(db, p)}
    shared_too = auth.has_role(auth.role_in(db, user, ws.id), "editor")
    rows = []
    for raw, name, color in zip(ids, names, colors):
        tag = by_id.get(_uuid(raw))
        if tag is None:
            raise HTTPException(404, "tag not found")
        if tag.project_id is None and not shared_too:  # an editor of this project only, or a custom role
            raise HTTPException(403, "a tag shared with every project needs the editor role in the workspace")
        name, color = str(name), str(color)
        new_name = name.strip()[:120]
        # Saving the theme's cobalt for a tag without a colour would pin it, so it no longer follows the theme.
        if color == "default":
            new_color = None
        elif re.fullmatch(r"#[0-9a-fA-F]{6}", color) and not (tag.color is None and color.lower() == DEFAULT_TAG_COLOR):
            new_color = color.lower() if color.lower() != (tag.color or "").lower() else tag.color
        else:
            new_color = tag.color
        rows.append((tag, name, color, new_name, new_color))
    errors: dict[uuid.UUID, str] = {}
    final = {tag.id: (new_name or tag.name) for tag, _, _, new_name, _ in rows}
    for tag, _, _, new_name, _ in rows:
        if not new_name:
            errors[tag.id] = "Give the tag a name."
    # Names are unique within a scope (the project's own tags, or the shared ones), whatever the case.
    others = db.scalars(select(Tag).where(Tag.workspace_id == ws.id)).all()
    for tag, _, _, new_name, _ in rows:
        if tag.id in errors or new_name == tag.name:  # a row left as it was is never the one to fix
            continue
        clash = next((o for o in others if o.id != tag.id and o.project_id == tag.project_id
                      and final.get(o.id, o.name).lower() == new_name.lower()), None)
        if clash is not None:
            errors[tag.id] = ("Another row has this name too." if final.get(clash.id, clash.name) != clash.name
                              else f"There is already a tag called “{clash.name}”"
                                   + (" shared with every project." if tag.project_id is None else " in this project."))
    if errors:
        n = len(errors)
        return _project_page(request, db, p, ws, status_code=422,
                             msg=f"Tags not saved: {n} {'row needs' if n == 1 else 'rows need'} fixing. Your changes are still in the list.",
                             tag_errors=errors, tag_typed={str(tag.id): (name, color) for tag, name, color, _, _ in rows})
    changed = [(tag, new_name, new_color) for tag, _, _, new_name, new_color in rows
               if new_name != tag.name or new_color != tag.color]
    # Two tags can swap names: free the old names first, so no step in between has two tags with one name.
    renamed = [tag for tag, new_name, _ in changed if new_name != tag.name]
    for tag in renamed:
        tag.name = f"~renaming {tag.id}"
    if renamed:
        db.flush()
    for tag, new_name, new_color in changed:
        tag.name, tag.color = new_name, new_color
    try:
        db.commit()
    except IntegrityError:  # a tag added in another tab meanwhile
        db.rollback()
        return _redirect(f"/p/{p.id}", "Tags not saved: another tag already has one of these names. Reload and try again.")
    n = len(changed)
    return _redirect(f"/p/{p.id}#tags", f"Saved {n} tag{'s' if n != 1 else ''}." if n else "No changes to save.")


@router.post("/w/{slug}/tags/{tag_id}/delete")
def delete_tag(slug: str, tag_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    tag = _tag(request, db, ws, tag_id, "editor")
    name = tag.name
    audit.record(db, "tag.deleted", request=request, actor=user, workspace_id=ws.id, target=name)
    gone = recycle_bin.put(db, "tag", tag, actor=user)
    db.commit()
    return _redirect(_back(request, f"/w/{slug}"), f"Deleted tag “{name}”. Its highlights are kept.{_bin_note()}",
                     undo=(slug, gone))


def _uuid_or_none(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


# --- projects --------------------------------------------------------------------

@router.get("/p/{project_id}", response_class=HTMLResponse)
def project(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    return _project_page(request, db, p, ws)


def _project_page(request: Request, db: Session, p: Project, ws: Workspace, status_code: int = 200, **extra) -> HTMLResponse:
    # Interviews a retention rule archived (app/retention.py) are listed only with ?archived=1.
    show_archived = request.query_params.get("archived") == "1"
    shown = Transcript.archived_at.is_not(None) if show_archived else Transcript.archived_at.is_(None)
    n_archived = db.scalar(select(func.count()).select_from(Transcript).where(Transcript.project_id == p.id,
                                                                              Transcript.archived_at.is_not(None)))
    n_transcripts = db.scalar(select(func.count()).select_from(Transcript).where(Transcript.project_id == p.id, shown))
    page = _page_of(request, n_transcripts)
    # The list needs no transcript text: leaving it out keeps a page of long interviews quick to load.
    transcripts = _paged(db, select(Transcript).options(defer(Transcript.body), defer(Transcript.segments))
                         .where(Transcript.project_id == p.id, shown)
                         .order_by(Transcript.interview_date.desc().nulls_last(), Transcript.created_at.desc(),
                                   Transcript.id.desc()), page)
    h_counts = dict(db.execute(select(Highlight.transcript_id, func.count()).where(Highlight.project_id == p.id)
                               .group_by(Highlight.transcript_id)).all())
    # One quote per listed interview for its card: the first highlight in reading order.
    t_quotes = dict(db.execute(select(Highlight.transcript_id, Highlight.text)
                               .where(Highlight.transcript_id.in_([t.id for t in transcripts]))
                               .distinct(Highlight.transcript_id)
                               .order_by(Highlight.transcript_id, Highlight.start_offset.nulls_last(),
                                         Highlight.created_at)).all()) if transcripts else {}
    tags = services.tags_for_project(db, p)
    ws_role, st = auth.role_in(db, request.state.user, ws.id), getattr(request.state, "plan_state", None)
    ws_editor = auth.has_role(ws_role, "editor")
    # Edit tags lists what this person may change: save_tags asks for the "highlights" permission, and for shared
    # tags the workspace's editor role
    edit_tags = [t for t in tags if t.project_id or ws_editor] if (
        auth.has_role(auth.project_role(db, request.state.user, p, ws_role, "highlights"), "editor")
        and (st is None or st.writable)) else []
    demo = demo_mode.enabled()
    samples = demo_mode.sample_questions(p.name) if demo else []
    # The demo's "start here" sheet points at the first interview in the sample project (Mina's).
    tour_first = None
    if demo and samples and n_transcripts:
        tour_first = min(db.scalars(select(Transcript).options(defer(Transcript.body), defer(Transcript.segments))
                                    .where(Transcript.project_id == p.id)).all(), key=lambda t: t.title)
    from app.ai import tag_suggest
    n_suggestions = tag_suggest.pending_count(db, p.id) if auth.has_role(request.state.role, "editor") else 0
    return _render(request, "project.html", status_code=status_code, ws=ws, project=p, transcripts=transcripts,
                   n_suggestions=n_suggestions,
                   first_run=_first_run(request, db, p, ws, n_transcripts, h_counts),
                   n_transcripts=n_transcripts, n_archived=n_archived, show_archived=show_archived, pager=_pager(request, page, n_transcripts, len(transcripts)),
                   h_counts=h_counts, t_quotes=t_quotes, sample_questions=samples, tour_first=tour_first, **extra,
                   unlinked=h_counts.get(None, 0), tags=tags, edit_tags=edit_tags, ws_editor=ws_editor,
                   tag_counts=spread.by_tag(db, ws.id, p.id),
                   fields=FIELDS, field_labels=FIELD_LABELS, jobs=transcription_jobs.jobs_for(db, p.id),
                   tx=transcription_jobs.info(), tx_worker=transcription_jobs.worker_running(db),
                   tx_hours=plan_usage.allowance(db, ws, getattr(request.state, "plan_state", None)),
                   languages=transcription_jobs.LANGUAGES, access=_access(request, db, p, ws),
                   has_imports=db.scalar(select(ImportBatch.id).where(ImportBatch.project_id == p.id,
                                                                      ImportBatch.status != "cancelled").limit(1))
                   is not None)


def _first_run(request: Request, db: Session, p: Project, ws: Workspace, n_transcripts: int,
               h_counts: dict) -> dict | None:
    """Which getting-started sheet the project page shows an editor after the first upload: 4 (highlight) while the
    project has transcripts but no highlights, 5 (ask a question) once it has highlights and no AI answer yet.
    Sheet 3 (no transcripts) is decided in the template. None in the demo, which has its own Start here sheet."""
    if demo_mode.enabled() or not n_transcripts:
        return None
    role, st = getattr(request.state, "role", None), getattr(request.state, "plan_state", None)
    if not auth.has_role(role, "editor") or (st is not None and not st.writable):
        return None
    if not sum(h_counts.values()):
        return {"step": 4}
    if db.scalar(select(AIResult.id).where(AIResult.project_id == p.id, AIResult.kind == "answer").limit(1)):
        return None
    return {"step": 5, "ai_ready": ai_settings.read(db, ws.id).source != "none"}


def _walkthrough(request: Request, db: Session, p: Project, ws: Workspace) -> dict | None:
    """The three steps shown on an interview while the project is new: 1 (select a passage) until the project has a
    highlight, then 3 (ask a question) until it has an AI answer. Step 2 (tag and save) is set in the browser while
    the new-highlight box is open. Same people and same end as the project page's guide sheets."""
    n = db.scalar(select(func.count(Highlight.id)).where(Highlight.project_id == p.id)) or 0
    run = _first_run(request, db, p, ws, 1, {"all": n})
    if run is None:
        return None
    return {"step": 1 if run["step"] == 4 else 3, "ai_ready": run.get("ai_ready", True)}


def _access(request: Request, db: Session, p: Project, ws: Workspace) -> dict:
    """Who can see the project, for its settings: the private_projects plan feature, and for a private
    project its people and the workspace members who could be added."""
    out = {"allowed": billing.allows(db, ws, "private_projects", getattr(request.state, "plan_state", None)),
           "people": [], "addable": []}
    if p.private:
        listed = set(db.scalars(select(ProjectMember.user_id).where(ProjectMember.project_id == p.id)))
        for m in db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == ws.id)
                            .order_by(WorkspaceMember.created_at)):
            if m.role == "owner":
                continue  # owners see every project, so they are never listed
            (out["people"] if m.user_id in listed else out["addable"]).append(m)
    if request.state.role == "owner":  # roles on this project (step 74, app/roles_web.py)
        from app import roles_web
        st = getattr(request.state, "plan_state", None)
        out["roles"] = roles_web.project_roles(db, p, ws) | {
            "allowed": billing.allows(db, ws, "project_permissions", st),
            "not_applied": roles_web.not_applied(db, ws, st, ("project_permissions",))}
    return out


@router.post("/p/{project_id}/edit")
def edit_project(request: Request, project_id: uuid.UUID, name: str = Form(...), description: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    if name.strip():
        p.name = name.strip()[:200]
    p.description = description.strip() or None
    db.commit()
    return _redirect(f"/p/{p.id}", "Saved.")


# --- private projects (auth.can_see_project; the hosted plans' "private_projects" feature) ---------------------
# Editors who can see a project choose who else sees it. Making it private, and adding people, needs the plan
# feature; taking people off and opening it to the workspace again never do.

@router.post("/p/{project_id}/private")
def make_private(request: Request, project_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    billing.require(db, ws, "private_projects", getattr(request.state, "plan_state", None))
    if not p.private:
        p.private = True
        if request.state.role != "owner" and not auth.is_project_member(db, user, p.id):
            db.add(ProjectMember(project_id=p.id, user_id=user.id, added_by=user.id))
        audit.record(db, "project.made_private", request=request, actor=user, workspace_id=ws.id, target=p.name,
                     project_id=str(p.id))
        db.commit()
    return _redirect(f"/p/{p.id}#access", "Private now: only workspace owners and the people you add can see it.")


def _project_access_change(request: Request, db: Session, project_id: uuid.UUID) -> tuple[Project, Workspace]:
    """For taking people off and opening a project up: editors, also while the workspace is read-only because
    of its plan, so access can always be narrowed back."""
    p, ws = _project(request, db, project_id, "viewer")
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, f"this needs the editor role in the workspace (you are {request.state.role})")
    return p, ws


@router.post("/p/{project_id}/shared")
def make_shared(request: Request, project_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project_access_change(request, db, project_id)
    if p.private:
        p.private = False
        db.execute(ProjectMember.__table__.delete().where(ProjectMember.project_id == p.id))
        audit.record(db, "project.made_shared", request=request, actor=user, workspace_id=ws.id, target=p.name,
                     project_id=str(p.id))
        db.commit()
    return _redirect(f"/p/{p.id}#access", "Everyone in the workspace can see this project now.")


@router.post("/p/{project_id}/people")
def add_project_person(request: Request, project_id: uuid.UUID, user_id: str = Form(""), user: User = WebUser,
                       db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    billing.require(db, ws, "private_projects", getattr(request.state, "plan_state", None))
    if not p.private:
        return _redirect(f"/p/{p.id}#access", "Make the project private first.")
    uid = _uuid_or_none(user_id)
    m = db.get(WorkspaceMember, (ws.id, uid)) if uid else None
    if m is None:
        return _redirect(f"/p/{p.id}#access", "Pick someone from the workspace.")
    if m.role != "owner" and not auth.is_project_member(db, m.user, p.id):
        db.add(ProjectMember(project_id=p.id, user_id=m.user_id, added_by=user.id))
        audit.record(db, "project.person_added", request=request, actor=user, workspace_id=ws.id, target=m.user.email,
                     project=p.name, project_id=str(p.id))
        db.commit()
    return _redirect(f"/p/{p.id}#access", f"{m.user.email} can see this project now.")


@router.post("/p/{project_id}/people/{user_id}/remove")
def remove_project_person(request: Request, project_id: uuid.UUID, user_id: uuid.UUID, user: User = WebUser,
                          db: Session = SessionDep):
    p, ws = _project_access_change(request, db, project_id)
    pm = db.get(ProjectMember, (p.id, user_id))
    if pm is None:
        raise HTTPException(404, "not on this project")
    gone = db.get(User, user_id)
    audit.record(db, "project.person_removed", request=request, actor=user, workspace_id=ws.id,
                 target=gone.email if gone else None, project=p.name, project_id=str(p.id))
    db.delete(pm)
    db.commit()
    if user_id == user.id and request.state.role != "owner":
        return _redirect(f"/w/{ws.slug}", f"You took yourself off “{p.name}”, so it's hidden from you now.")
    return _redirect(f"/p/{p.id}#access", f"{gone.email if gone else 'They'} can no longer see this project.")


@router.post("/p/{project_id}/delete")
def delete_project(request: Request, project_id: uuid.UUID, confirm: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    if confirm.strip() != p.name:
        return _redirect(f"/p/{p.id}", "Type the project name exactly to delete it.")
    audit.record(db, "project.deleted", request=request, actor=user, workspace_id=ws.id, target=p.name,
                 project_id=str(p.id))
    gone = recycle_bin.put(db, "project", p, actor=user)
    db.commit()
    return _redirect(f"/w/{ws.slug}", f"Deleted project “{p.name}”.{_bin_note()}", undo=(ws.slug, gone))


@router.post("/p/{project_id}/transcripts/paste")
async def paste_transcript(request: Request, project_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    # Read the form here: the usual form reading stops at 1 MB a field, below the 5 MB that pasted text may be.
    try:
        form = await request.form(max_part_size=services.MAX_UPLOAD_BYTES + 64 * 1024)
    except Exception:  # a field even larger than that
        return _redirect(f"/p/{p.id}", "Not added. The pasted text is larger than 5 MB. Split it, or save it as "
                                       "a file and upload it.")
    title, body = str(form.get("title") or ""), str(form.get("body") or "")
    participant, interview_date = str(form.get("participant") or ""), str(form.get("interview_date") or "")
    if not title.strip() or not body.strip():
        return _redirect(f"/p/{p.id}", "A transcript needs a title and some text.")
    try:
        d = date.fromisoformat(interview_date.strip()) if interview_date.strip() else None
    except ValueError:
        return _redirect(f"/p/{p.id}", "Not added: the interview date wasn't understood. Use YYYY-MM-DD.")
    item = import_batches.read(0, title.strip()[:300], body.encode("utf-8", "surrogatepass"), title=title,
                               participant=services.clean_participant(participant), interview_date=d, pasted=True)
    if item.ok:
        import_batches.check(db, p, [item])
        if item.duplicate:  # held back with a warning; "Add anyway" on the next page adds it on purpose
            batch = import_batches.new_batch(db, p, "interviews", item.title, user, status="preview")
            import_batches.stage(db, p, batch, [item])
            db.commit()
            return _redirect(f"/p/{p.id}/imports/{batch.id}")
    try:
        t = services.transcript_from_paste(db, p, title, body, participant.strip() or None, d)
    except HTTPException as e:
        db.rollback()
        detail = str(e.detail)
        return _redirect(f"/p/{p.id}", f"Not added. {detail[:1].upper() + detail[1:]}")
    return _redirect(f"/p/{p.id}/t/{t.id}")


@router.post("/p/{project_id}/transcripts/upload", response_class=HTMLResponse)
def upload_transcripts(project_id: uuid.UUID, request: Request, files: list[UploadFile] = File(...),
                             preview: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    """One upload is one import (app/imports.py). Files that look like interviews already here, or a preview
    someone asked for, wait on the preview page; otherwise everything is added at once."""
    p, ws = _project(request, db, project_id, "editor")
    items = []
    for f in files:
        if not f.filename:
            continue
        items.append(import_batches.read(len(items), f.filename, f.file.read(services.MAX_UPLOAD_BYTES + 1)))
    if not items:
        return _redirect(f"/p/{p.id}", "Choose at least one file.")
    return _import_items(db, p, user, items, bool(preview))


def _import_items(db: Session, p: Project, user: User, items: list, preview: bool) -> RedirectResponse:
    """Add read files as one import (also used by the Google Drive import, app/integrations/web.py)."""
    import_batches.check(db, p, items)
    label = import_batches.batch_label([it.filename for it in items])
    if preview or import_batches.needs_decision(items):
        batch = import_batches.new_batch(db, p, "interviews", label, user, status="preview")
        import_batches.stage(db, p, batch, items)
        db.commit()
        return _redirect(f"/p/{p.id}/imports/{batch.id}")
    batch = import_batches.new_batch(db, p, "interviews", label, user)
    report = import_batches.save(db, p, batch, items)
    if not report.get("failed") and not any(e.get("note") for e in report.get("imported", [])):
        n = len(report.get("imported", []))
        return _redirect(f"/p/{p.id}", f"Added {n} transcript{'s' if n != 1 else ''}.")
    return _redirect(f"/p/{p.id}/imports/{batch.id}")


CARRY_LIMIT = 700 * 1024  # form fields are capped at 1 MB; base64 adds a third
FIELD_LABELS = {"text": "Highlight text", "title": "Title", "tags": "Tags", "transcript": "Transcript it came from",
                "note": "Note", "participant": "Participant", "id": "Dovetail id", "url": "Dovetail link",
                "created": "Date", "start": "Start time", "end": "End time"}


@router.post("/p/{project_id}/import", response_class=HTMLResponse)
async def import_csv(project_id: uuid.UUID, request: Request, file: UploadFile | None = File(None),
                     dry_run: str = Form(""), carried: str = Form(""), filename: str = Form(""),
                     user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    form = await request.form()
    mapping = {f: str(form.get(f"map_{f}")).strip() for f in FIELDS if str(form.get(f"map_{f}") or "").strip()}
    if file is not None and file.filename:
        data, filename = await file.read(20 * 1024 * 1024 + 1), file.filename
    elif carried:  # the preview page carries a small file forward so it need not be chosen again
        try:
            data = base64.b64decode(carried, validate=True)
        except ValueError:
            data = b""
    else:
        return _redirect(f"/p/{p.id}", "Choose a CSV file to import.")
    allow_dups = bool(form.get("allow_duplicates"))
    # "Match sources to interviews" on the preview: srcname_N is a source in the CSV, srcmap_N the interview chosen
    source_map = {}
    for key in form.keys():
        if key.startswith("srcname_"):
            chosen = str(form.get("srcmap_" + key[8:]) or "").strip()
            if chosen:
                source_map[str(form.get(key))] = chosen
    batch = None
    try:
        if not dry_run:
            batch = import_batches.new_batch(db, p, "dovetail_csv", filename or "highlights.csv", user)
        # in a worker thread: a big CSV would otherwise stop every other request while it is read
        report = await run_in_threadpool(import_dovetail_csv, db, p, data, mapping or None, dry_run=bool(dry_run),
                                         allow_duplicates=allow_dups, source_map=source_map, batch=batch)
        error = None
    except CsvImportError as e:
        db.rollback()
        msg = e.web or str(e)
        report, error = None, msg[:1].upper() + msg[1:] + ("" if msg.endswith(".") else ".")
        batch = None
    if batch is not None:
        import_batches.record_csv(db, batch, report)
        db.commit()
        n = report.created
        return _redirect(f"/p/{p.id}/imports/{batch.id}", f"Imported {n} highlight{'s' if n != 1 else ''}.")
    carry = base64.b64encode(data).decode() if len(data) <= CARRY_LIMIT else ""
    transcripts = [] if error else db.execute(select(Transcript.id, Transcript.title).where(
        Transcript.project_id == p.id).order_by(func.lower(Transcript.title))).all()
    return _render(request, "import_report.html", ws=ws, project=p, report=report, error=error,
                   filename=filename, fields=FIELDS, mapping=mapping, carry=carry, field_labels=FIELD_LABELS,
                   columns=_csv_columns(data) if error else [], transcripts=transcripts, source_map=source_map,
                   allow_dups=allow_dups)


def _csv_columns(data: bytes) -> list[str]:
    """The file's column names, to choose from when the import couldn't find a column; none if it can't be read."""
    try:
        headers, _ = read_dovetail_csv(data)
    except CsvImportError:
        return []
    return list(dict.fromkeys(h for h in headers if h))


def _tag_param(value: str) -> uuid.UUID | None:
    """A tag filter from the address; a value that is not a tag id is ignored, not an error page."""
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


@router.get("/p/{project_id}/highlights", response_class=HTMLResponse)
def highlights(project_id: uuid.UUID, request: Request, tag: str = "", untagged: str = "", user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    q = select(Highlight).where(Highlight.project_id == p.id)
    tag_id = _tag_param(tag)
    if tag_id:
        q = q.where(Highlight.tags.any(Tag.id == tag_id))
    if untagged:
        q = q.where(~Highlight.tags.any())
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    page = _page_of(request, total)
    items = _paged(db, q.order_by(Highlight.created_at.desc(), Highlight.id.desc()), page)
    titles, recordings = _transcript_names(db, p.id)
    tags = services.tags_for_project(db, p)
    from app import collections_web, comments
    return _render(request, "highlights.html", ws=ws, project=p, items=items, titles=titles, recordings=recordings,
                   hl_talk=comments.counts(db, "highlight", [h.id for h in items]),
                   talk_on=billing.allows(db, ws, comments.FEATURE, getattr(request.state, "plan_state", None)),
                   filtered=spread.of_query(db, q) if tag_id or untagged else None,
                   tags=tags, total=total, pager=_pager(request, page, total, len(items)),
                   tag_id=tag_id, untagged=bool(untagged), tag_counts=spread.by_tag(db, ws.id, p.id),
                   collect=collections_web.picker(request, db, ws) if tag_id or untagged else None)


# --- transcripts -----------------------------------------------------------------

def _transcript_names(db: Session, project_id: uuid.UUID) -> tuple[dict, dict]:
    """{transcript id: title} and {transcript id: recording link} for a project's transcripts."""
    rows = db.execute(select(Transcript.id, Transcript.title, Transcript.recording_url)
                      .where(Transcript.project_id == project_id)).all()
    return {r.id: r.title for r in rows}, {r.id: r.recording_url for r in rows if r.recording_url}


def _transcript(db: Session, p: Project, transcript_id: uuid.UUID) -> Transcript:
    t = db.get(Transcript, transcript_id)
    if t is None or t.project_id != p.id:
        raise HTTPException(404, "transcript not found")
    return t


def render_body(t: Transcript, items: list[Highlight], found: tuple[int, int] | None = None, mark: str = "") -> Markup:
    """Transcript text as spans. The text nodes add up to exactly `t.body`, so the
    browser can turn a selection into character offsets. Timestamps are drawn with
    CSS (::before), which keeps them out of the selected text. `found` marks the passage a search result
    points at (class "found"; its first span has id "found"). `mark` adds classes to that passage: "cited" when it
    is a quote an AI answer or summary cited (described by the note above the transcript), "stale" when the quoted
    words were edited away and the passage only shows where they were."""
    cuts = {0, len(t.body)}
    if found:
        cuts.update(found)
    seg_at: dict[int, dict] = {}
    speaker_end: set[int] = set()
    for seg in t.segments or []:
        o = seg.get("offset", 0)
        cuts.add(o)
        seg_at[o] = seg
        if seg.get("speaker"):
            e = o + len(seg["speaker"]) + 1
            cuts.add(e)
            speaker_end.add(o)
    spans = [(h.start_offset, h.end_offset, h.id) for h in items if h.start_offset is not None]
    for s, e, _ in spans:
        cuts.update((s, e))
    unsure, check = transcription_marks(t.segments)  # words and parts a recording's speech model was unsure of
    for s, e, _ in unsure + check:
        cuts.update((s, e))
    points = sorted(c for c in cuts if 0 <= c <= len(t.body))
    # Every interval starts and ends on a cut point, so a chunk [a, b) lies inside [s, e) exactly when s <= a < e.
    # One sweep over the points keeps the open intervals, instead of testing every interval for every chunk
    # (that was quadratic: a long recording with many unsure words took seconds to draw).
    starts: dict[int, list] = {}
    ends: dict[int, list] = {}
    for kind, items_ in (("h", spans), ("u", unsure), ("c", check)):
        for n, (s, e, v) in enumerate(items_):
            s, e = max(s, 0), min(e, len(t.body))
            if s < e:
                starts.setdefault(s, []).append((kind, n, v))
                ends.setdefault(e, []).append((kind, n, v))
    open_h: dict[int, object] = {}
    open_u: set[int] = set()
    open_c: dict[int, str] = {}
    out = []
    for a, b in zip(points, points[1:]):
        for kind, n, _ in ends.get(a, ()):
            if kind == "h":
                open_h.pop(n, None)
            elif kind == "u":
                open_u.discard(n)
            else:
                open_c.pop(n, None)
        for kind, n, v in starts.get(a, ()):
            if kind == "h":
                open_h[n] = v
            elif kind == "u":
                open_u.add(n)
            else:
                open_c[n] = v
        chunk = t.body[a:b]
        ids = [str(open_h[n]) for n in sorted(open_h)]
        cls, attrs = [], ""
        if a in seg_at:
            seg = seg_at[a]
            cls.append("seg")
            if seg.get("start_ms") is not None:
                attrs += f' data-ts="{fmt_ms(seg["start_ms"])}"'
        if a in speaker_end:
            cls.append("spk")
        if ids:
            cls.append("hl")
            cls.append(f"hl{min(len(ids), 3)}")
            attrs += f' data-h="{" ".join(ids)}"'
        if found and found[0] <= a and b <= found[1]:
            cls.append("found")
            cls.extend(mark.split())
            if a == found[0]:
                attrs = ' id="found" tabindex="-1"' + attrs
                if mark:
                    attrs += ' aria-describedby="cite-from cite-status"'
        if open_u:
            cls.append("unsure")
        why = open_c[min(open_c)] if open_c else None
        if why:
            cls.append("check")
            attrs += f' title="{escape(why)}"'
        if cls or attrs:
            out.append(f'<span class="{" ".join(cls)}"{attrs}>{escape(chunk)}</span>')
        else:
            out.append(str(escape(chunk)))
    return Markup("".join(out))


def _cited(db: Session, p: Project, t: Transcript, ref: str) -> dict | None:
    """?cite=<result id>.<n>: a quote an AI answer or summary of this project cited from this transcript, where it
    sits now, and where "Back" goes. Anything else (another project's result, another transcript) is ignored."""
    parsed = citations.parse_ref(ref)
    r = db.get(AIResult, parsed[0]) if parsed else None
    if r is None or r.project_id != p.id:
        return None
    n = parsed[1]
    c = citations.item(r, n)
    if c is None or citations.transcript_id_of(r, c) != str(t.id):
        return None
    if r.kind == "answer":
        back, question = f"/p/{p.id}/ai?r={r.id}#ref-{r.id}-{n}", (r.result or {}).get("question") or r.question
    else:
        back, question = f"#kp-{n}", None
    return {"n": n, "kind": r.kind, "question": question, "back": back, "quote": c.get("quote", ""),
            "place": citations.place_of(t.body, c)}


def _neighbours(db: Session, p: Project, t: Transcript) -> dict:
    """The interviews before and after this one in the project page's list (newest interview date first), for the
    Previous and Next links and the n / p keys. Ids and titles only."""
    rows = db.execute(select(Transcript.id, Transcript.title).where(Transcript.project_id == p.id)
                      .order_by(Transcript.interview_date.desc().nulls_last(), Transcript.created_at.desc(),
                                Transcript.id.desc())).all()
    i = next((n for n, r in enumerate(rows) if r.id == t.id), None)
    if i is None:
        return {"prev": None, "next": None}
    return {"prev": rows[i - 1] if i > 0 else None, "next": rows[i + 1] if i + 1 < len(rows) else None}


@router.get("/p/{project_id}/t/{transcript_id}", response_class=HTMLResponse)
def transcript(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, at: str = "", src: str = "",
               cite: str = "", user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    t = _transcript(db, p, transcript_id)
    found = None  # ?at=START-END from a search result: the passage to show
    if m := re.fullmatch(r"(\d{1,9})-(\d{1,9})", at):
        s0, e0 = int(m[1]), min(int(m[2]), len(t.body))
        found = (s0, e0) if s0 < e0 else None
    cited, mark = _cited(db, p, t, cite) if cite else None, ""
    if cited and cited["place"].found:  # a cited quote: the quote itself, found again if the text moved
        found = (cited["place"].start, cited["place"].end)
        mark = "cited stale" if cited["place"].status == "changed" else "cited"
    access_log.record_request_view(db, request, t, ws.id)
    db.commit()
    usage.record("transcript_opened", ws.id)
    if src == "cite" or cited:  # from a quote an AI answer cited
        usage.record("citation_opened", ws.id)
    items = db.scalars(select(Highlight).where(Highlight.transcript_id == t.id).order_by(Highlight.start_offset)).all()
    tags = services.tags_for_project(db, p)
    summary = _latest(db, p.id, "summary", t.id)
    summary = summary[0] if summary else None
    from app import comments, comments_web
    talk = comments_web.discussion(request, db, p, ws, comments.target(db, p, "transcript", t.id), user)
    suggestions, sugg_run = [], None
    if auth.has_role(request.state.role, "editor"):  # AI tag suggestions (app/ai/tag_suggest.py): editors decide
        from app.ai import tag_suggest
        suggestions, sugg_run = tag_suggest.groups(tag_suggest.pending(db, p.id, t.id)), tag_suggest.last_run(db, t.id)
    return _render(request, "transcript.html", ws=ws, project=p, t=t, items=items, near=_neighbours(db, p, t),
                   suggestions=suggestions, sugg_run=sugg_run,
                   body_html=render_body(t, items, found, mark), cited=cited,
                   talk=talk, hl_talk=comments.counts(db, "highlight", [h.id for h in items]),
                   correctable=correct.correctable(t), to_check=to_check(t.segments),
                   summary=summary, places=citations.places(db, p.id, [summary] if summary else []),
                   tags=tags, tags_data=[{"id": str(x.id), "name": x.name} for x in tags],
                   walk=_walkthrough(request, db, p, ws), redact_reminder=_redact_reminder(db, ws, t))


def _redact_reminder(db: Session, ws: Workspace, t: Transcript) -> int:
    """With the workspace's redaction reminder on (app/redaction_web.py): how many details look sensitive."""
    from app import redaction
    from app.models import RedactionRules
    rules = db.get(RedactionRules, ws.id)
    if rules is None or not rules.remind:
        return 0
    return len(redaction.detect(t, rules.kinds or [], [], list(rules.terms or [])))


@router.post("/p/{project_id}/t/{transcript_id}/edit")
async def edit_transcript(request: Request, project_id: uuid.UUID, transcript_id: uuid.UUID, title: str = Form(...),
                          participant: str = Form(""), interview_date: str = Form(""), user: User = WebUser,
                          db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    form = await request.form()  # read directly: FastAPI turns an empty field into "not sent", and empty removes the link
    if "recording_url" in form:  # forms without the field leave the link as it is
        try:
            t.recording_url = recording.clean_url(str(form["recording_url"]))
        except recording.BadRecordingUrl as e:
            db.rollback()
            return _redirect(f"/p/{p.id}/t/{t.id}#details", f"Not saved. {e}")
    if clean_text(title).strip():
        t.title = clean_text(title).strip()[:300]
    t.participant = clean_text(participant).strip()[:200] or None
    try:
        t.interview_date = date.fromisoformat(interview_date.strip()) if interview_date.strip() else None
    except ValueError:
        db.rollback()
        return _redirect(f"/p/{p.id}/t/{t.id}#details", "Not saved: the date wasn't understood. Use YYYY-MM-DD.")
    db.commit()
    return _redirect(f"/p/{p.id}/t/{t.id}", "Saved.")


@router.post("/p/{project_id}/t/{transcript_id}/delete")
def delete_transcript(request: Request, project_id: uuid.UUID, transcript_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    audit.record(db, "transcript.deleted", request=request, actor=user, workspace_id=p.workspace_id, target=t.title,
                 project=p.name)
    gone = recycle_bin.put(db, "transcript", t, actor=user)
    db.commit()
    return _redirect(f"/p/{p.id}", f"Deleted “{t.title}” and its highlights.{_bin_note()}", undo=(ws.slug, gone))


@router.post("/p/{project_id}/t/{transcript_id}/highlights")
async def add_highlight(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    """Called by transcript.js with JSON {start, end, note, tag_ids, new_tags}."""
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    try:
        data = await request.json()
        start, end = int(data["start"]), int(data["end"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, "expected JSON with start and end")
    if not isinstance(data, dict):
        raise HTTPException(422, "expected JSON with start and end")
    note = data.get("note")
    if note is not None and not isinstance(note, str):
        raise HTTPException(422, "note must be text")
    tags = services.usable_tags(db, p, [_uuid(x) for x in _text_list(data.get("tag_ids"))])
    for name in _text_list(data.get("new_tags")):
        if str(name).strip():
            tag = services.get_or_create_tag(db, p, str(name))
            if tag not in tags:
                tags.append(tag)
    h = services.create_highlight(db, p, t, start, end, note, tags)
    usage.record("highlight_saved", p.workspace_id)
    if tags:
        usage.record("tag_applied", p.workspace_id)
    return JSONResponse({"id": str(h.id)}, status_code=201)


# --- highlights ------------------------------------------------------------------

def _highlight(db: Session, p: Project, highlight_id: uuid.UUID) -> Highlight:
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id != p.id:
        raise HTTPException(404, "highlight not found")
    return h


def _hl_back(request: Request, p: Project, h: Highlight) -> str:
    default = f"/p/{p.id}/t/{h.transcript_id}#h-{h.id}" if h.transcript_id else f"/p/{p.id}/highlights"
    return _back(request, default)


@router.post("/p/{project_id}/h/{highlight_id}/tag")
def tag_highlight(project_id: uuid.UUID, highlight_id: uuid.UUID, request: Request, name: str = Form(""),
                  tag_id: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    h = _highlight(db, p, highlight_id)
    if tag_id:
        (tag,) = services.usable_tags(db, p, [_uuid(tag_id)])
    elif name.strip():
        tag = services.get_or_create_tag(db, p, name)
    else:
        return _redirect(_hl_back(request, p, h))
    if tag not in h.tags:
        h.tags.append(tag)
    db.commit()
    usage.record("tag_applied", p.workspace_id)
    return _redirect(_hl_back(request, p, h))


@router.post("/p/{project_id}/h/{highlight_id}/untag/{tag_id}")
def untag_highlight(project_id: uuid.UUID, highlight_id: uuid.UUID, tag_id: uuid.UUID, request: Request,
                    user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    h = _highlight(db, p, highlight_id)
    h.tags = [t for t in h.tags if t.id != tag_id]
    db.commit()
    return _redirect(_hl_back(request, p, h))


@router.post("/p/{project_id}/h/{highlight_id}/note")
def note_highlight(project_id: uuid.UUID, highlight_id: uuid.UUID, request: Request, note: str = Form(""),
                   user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    h = _highlight(db, p, highlight_id)
    h.note = note.strip() or None
    db.commit()
    return _redirect(_hl_back(request, p, h))


@router.post("/p/{project_id}/h/{highlight_id}/delete")
def delete_highlight(project_id: uuid.UUID, highlight_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    h = _highlight(db, p, highlight_id)
    back = _back(request, f"/p/{p.id}/t/{h.transcript_id}" if h.transcript_id else f"/p/{p.id}/highlights")
    audit.record(db, "highlight.deleted", request=request, actor=user, workspace_id=p.workspace_id,
                 target=audit.preview(h.text), project=p.name)
    gone = recycle_bin.put(db, "highlight", h, actor=user)
    db.commit()
    return _redirect(back.split("#")[0], f"Highlight deleted.{_bin_note()}", undo=(ws.slug, gone))


# --- AI ---------------------------------------------------------------------------
# Every AI action is a plain form post that runs the call, saves the result and
# redirects to a page that shows it. Errors come back as the flash message.

def _cite_links(answer: str, result_id=None, cites=(), project_id=None, places=None) -> Markup:
    """Escape an answer and turn [1], [2] into links. A quote that is still in its interview opens the interview at
    the quote; any other goes to its entry under the answer (#c-<result id>-<n>), which says what is wrong with it.
    The first [n] of each number carries id ref-<result id>-<n>, so "Back to the answer" returns to it.
    Called with a prefix alone (cross-project answers), [n] links to #<prefix>-<n> on the same page."""
    if project_id is None:
        prefix = result_id or "c"
        return Markup(re.sub(r"\[(\d{1,2})\]", rf'<a class="cite" href="#{prefix}-\1">[\1]</a>', str(escape(answer))))
    by_n = {c.get("n"): c for c in cites or []}
    seen: set[int] = set()

    def link(m: re.Match) -> str:
        n = int(m[1])
        c, place = by_n.get(n), (places or {}).get(f"{result_id}.{n}")
        anchor = "" if n in seen else f' id="ref-{result_id}-{n}"'
        seen.add(n)
        if c and c.get("transcript_id") and place and place.found and place.status != "changed":
            href = f"/p/{project_id}/t/{c['transcript_id']}?cite={result_id}.{n}#found"
            label = f"Quote {n}, in {c.get('transcript_title') or 'the interview'}"
        else:
            href, label = f"#c-{result_id}-{n}", f"Quote {n}, below"
        return f'<a class="cite"{anchor} href="{href}" title="{escape(label)}" aria-label="{escape(label)}">[{n}]</a>'

    return Markup(re.sub(r"\[(\d{1,2})\]", link, str(escape(answer))))


templates.env.filters["cite_links"] = _cite_links


@router.get("/w/{slug}/ai-settings", response_class=HTMLResponse)
def ai_settings_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    """The workspace's AI provider and key, suggested tags on new interviews and search by meaning (owners)."""
    ws = _ws(request, db, slug, "owner")
    return _render(request, "ai_settings.html", ws=ws, ai=ai_settings.read(db, ws.id), meaning_status=meaning.status(db, ws))


@router.post("/w/{slug}/ai-settings")
def save_ai_settings(request: Request, slug: str, model: str = Form(""), api_key: str = Form(""), remove: str = Form(""),
                     provider: str = Form("anthropic"), base_url: str = Form(""), api_version: str = Form(""),
                     user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    if remove:
        ai_settings.clear(db, ws.id)
        audit.record(db, "ai_key.removed", request=request, actor=user, workspace_id=ws.id)
        db.commit()
        return _redirect(f"/w/{slug}/ai-settings", "Removed this workspace's AI settings.")
    try:
        saved = ai_settings.save(db, ws.id, provider, model, api_key, base_url, api_version)
    except AIError as e:
        return _redirect(f"/w/{slug}/ai-settings", e.message, help=e.help)
    audit.record(db, "ai_key.saved" if api_key.strip() else "ai_settings.saved", request=request, actor=user,
                 workspace_id=ws.id, **ai_settings.audit_details(saved))
    db.commit()
    msg = "Saved AI settings." + (" The key is stored encrypted." if api_key.strip() else "")
    return _redirect(f"/w/{slug}/ai-settings", msg + (" " + saved.notice if saved.notice else ""))


def _latest(db: Session, project_id: uuid.UUID, kind: str, transcript_id: uuid.UUID | None = None, limit: int = 1):
    q = select(AIResult).where(AIResult.project_id == project_id, AIResult.kind == kind)
    if transcript_id is not None:
        q = q.where(AIResult.transcript_id == transcript_id)
    return db.scalars(q.order_by(AIResult.created_at.desc()).limit(limit)).all()


@router.get("/p/{project_id}/ai", response_class=HTMLResponse)
def ai_page(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    themes = _latest(db, p.id, "themes")
    answers = _latest(db, p.id, "answer", limit=10)
    selected = request.query_params.get("r")
    if selected and not any(str(a.id) == selected for a in answers):
        # An older answer (back from one of its quotes, or a link to it) is shown even when ten newer ones exist.
        try:
            older = db.get(AIResult, uuid.UUID(selected))
        except ValueError:
            older = None
        if older and older.project_id == p.id and older.kind == "answer":
            answers.insert(0, older)
    if selected:  # show the answer that was just asked first
        answers.sort(key=lambda a: str(a.id) != selected)
    samples = demo_mode.sample_questions(p.name) if demo_mode.enabled() else []
    # After a question the demo can't answer, the closest prepared ones (indexes, never the visitor's own text).
    closest = [samples[i] for i in _ints(request.query_params.get("try"), len(samples))]
    # An empty project can't be asked or grouped yet: the page says what is needed first instead of offering it.
    n_transcripts = db.scalar(select(func.count()).select_from(Transcript).where(Transcript.project_id == p.id))
    n_highlights = db.scalar(select(func.count()).select_from(Highlight).where(Highlight.project_id == p.id))
    # How widely each theme and answer is spread, from today's highlights and participant names (app/spread.py).
    theme_spreads = [spread.of_highlights(db, p.id, [h.get("id") for h in th.get("highlights", [])])
                     for th in themes[0].result.get("themes", [])] if themes else []
    answer_spreads = {a.id: spread.of_transcripts(db, p.id, [c.get("transcript_id") for c in a.result.get("citations", [])
                                                             if c.get("verified")]) for a in answers}
    return _render(request, "ai.html", ws=ws, project=p, themes=themes[0] if themes else None, answers=answers,
                   theme_spreads=theme_spreads, answer_spreads=answer_spreads,
                   n_transcripts=n_transcripts, n_highlights=n_highlights, places=citations.places(db, p.id, answers),
                   recordings={str(k): v for k, v in _transcript_names(db, p.id)[1].items()},
                   ai=ai_settings.read(db, ws.id), sample_questions=closest + [q for q in samples if q not in closest],
                   closest=closest, prefill=request.query_params.get("q", "")[:2000],
                   template_questions=[] if samples else team.questions(db, ws, getattr(request.state, "plan_state", None)))


def _ints(raw: str | None, below: int, most: int = 3) -> list[int]:
    out: list[int] = []
    for part in (raw or "").split(",")[:most]:
        if part.isdigit() and int(part) < below and int(part) not in out:
            out.append(int(part))
    return out


@router.post("/p/{project_id}/ai/themes")
def ai_themes(request: Request, project_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    try:
        analysis.themes(db, p)
    except AIError as e:
        return _redirect(f"/p/{p.id}/ai", e.message, help=e.help)
    return _redirect(f"/p/{p.id}/ai#themes")


@router.post("/p/{project_id}/ai/ask")
def ai_ask(request: Request, project_id: uuid.UUID, question: str = Form(""), via: str = Form(""),
           user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    if via == "sample":  # one of the demo's sample question buttons; typed questions are never counted
        usage.record("sample_question", p.workspace_id)
    if demo_mode.enabled():
        # Prepared answers never change, so a question already answered here just opens that answer again.
        script = demo_mode.match_question(question, demo_mode.questions(p.name))
        same = script and next((a for a in _latest(db, p.id, "answer", limit=50)
                                if demo_mode.match_question(a.result.get("question", ""), [script])), None)
        if same:
            return _redirect(f"/p/{p.id}/ai?r={same.id}#answer-{same.id}")
    try:
        r = analysis.ask(db, p, question)
    except demo_mode.DemoNoAnswer as e:
        near = demo_mode.suggest(question, p.name)
        return _redirect(f"/p/{p.id}/ai" + (f"?try={','.join(map(str, near))}" if near else "") + "#answers", e.message)
    except AIError as e:
        return _redirect(f"/p/{p.id}/ai", e.message, help=e.help)
    return _redirect(f"/p/{p.id}/ai?r={r.id}#answer-{r.id}")  # the new answer itself, not the top of the section


@router.post("/p/{project_id}/ai/results/{result_id}/themes/{index}/tag")
def ai_theme_tag(request: Request, project_id: uuid.UUID, result_id: uuid.UUID, index: int, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    result = db.get(AIResult, result_id)
    if result is None:
        raise HTTPException(404, "result not found")
    try:
        tag, n = ai_settings.save_theme_as_tag(db, p, result, index)
    except AIError as e:
        return _redirect(f"/p/{p.id}/ai", e.message, help=e.help)
    return _redirect(f"/p/{p.id}/ai#themes", f"Tag “{tag.name}” added to {n} highlight{'s' if n != 1 else ''}.")


@router.post("/p/{project_id}/t/{transcript_id}/ai/summary")
def ai_summary(request: Request, project_id: uuid.UUID, transcript_id: uuid.UUID, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    try:
        analysis.summarize(db, t)
    except AIError as e:
        return _redirect(f"/p/{p.id}/t/{t.id}", e.message, help=e.help)
    return _redirect(f"/p/{p.id}/t/{t.id}#summary")


@router.post("/p/{project_id}/t/{transcript_id}/ai/highlight")
def ai_quote_to_highlight(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request,
                          start: int = Form(...), end: int = Form(...), quote: str = Form(""), user: User = WebUser,
                          db: Session = SessionDep):
    """Save a quote that an AI summary or answer cited as a highlight."""
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    back = _back(request, f"/p/{p.id}/t/{t.id}")
    if quote.strip():
        # The offsets were worked out when the answer was made; a correction since then moves the text, so the
        # quote itself decides. Where it no longer sits at those offsets, find it again.
        if textmatch.find_span(t.body[start:end] if 0 <= start < end <= len(t.body) else "", quote) is None:
            span = textmatch.find_span(t.body, quote)
            if span is None:
                return _redirect(back, "Not saved: this quote is no longer in the transcript, which was edited "
                                       "after the answer was made.")
            start, end = span
    existing = db.scalar(select(Highlight).where(Highlight.transcript_id == t.id, Highlight.start_offset == start,
                                                 Highlight.end_offset == end))
    try:
        h = existing or services.create_highlight(db, p, t, start, end)
    except HTTPException:
        db.rollback()
        return _redirect(back, "Not saved: this quote no longer lines up with the transcript.")
    if not existing:
        usage.record("highlight_saved", p.workspace_id)
    return _redirect(_back(request, f"/p/{p.id}/t/{t.id}#h-{h.id}"), "Already a highlight." if existing else "Saved as a highlight.")

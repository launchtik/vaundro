"""Pages and forms for comments, @mentions and the inbox (app/comments.py).

Anyone who can see a project may comment in it (viewers too); writing and editing need the "comments" plan feature
(Team and Business on the hosted service, everything when self-hosted) and a workspace that isn't read-only because of
its plan. Deleting is always allowed: your own comments, or any comment in a workspace you own.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, billing, comments, services, usage
from app.api.deps import SessionDep
from app.models import Comment, Highlight, Project, Transcript, User, Workspace
from app.web import WebUser, _pager, _page_of, _project, _redirect, _render, templates

router = APIRouter(include_in_schema=False)


def _can_write(request: Request, db: Session, ws: Workspace) -> None:
    """Refuse a new or changed comment when the plan doesn't include comments or the workspace is read-only."""
    st = getattr(request.state, "plan_state", None)
    billing.require(db, ws, comments.FEATURE, st)
    if billing.enabled():
        billing.check_writable(db, ws, st)


def discussion(request: Request, db: Session, p: Project, ws: Workspace, t: comments.Target, user: User) -> dict:
    """What the _comments.html section needs, for any page that shows a discussion."""
    views = comments.thread(db, t, user, getattr(request.state, "role", None))
    allowed = billing.allows(db, ws, comments.FEATURE, getattr(request.state, "plan_state", None))
    st = getattr(request.state, "plan_state", None)
    writable = allowed and (st is None or st.writable)
    everyone = comments.people(db, p) if writable else []
    return {"target": t, "thread": views, "n": comments.count(views), "can_comment": writable,
            "people": [(u, comments.handle(u, everyone)) for u in everyone if u.id != user.id]}


templates.env.globals["comment_discussion_kinds"] = comments.KIND_WORDS


def _comment(db: Session, p: Project, comment_id: uuid.UUID) -> Comment:
    c = db.get(Comment, comment_id)
    if c is None or c.project_id != p.id:
        raise HTTPException(404, "comment not found")
    return c


@router.post("/p/{project_id}/comments")
async def comment_add(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    form = await request.form()
    try:
        t = comments.target(db, p, *comments.parse_key(str(form.get("on", ""))))
    except LookupError:
        raise HTTPException(404, "not found")
    _can_write(request, db, ws)
    parent = None
    if raw := str(form.get("reply_to", "")):
        try:
            parent = uuid.UUID(raw)
        except ValueError:
            raise HTTPException(404, "comment not found")
    also = []
    for raw in form.getlist("mention"):
        try:
            also.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    try:
        c, unclear = comments.add(db, p, user, t, str(form.get("body", "")), parent_id=parent, also=also)
    except comments.CommentError as e:
        return _redirect(f"{t.url}#{'c-' + str(parent) if parent else 'comments'}", str(e))
    db.commit()
    usage.record("comment_added", p.workspace_id)
    return _redirect(f"{t.url}#c-{c.id}", _unclear_note(unclear))


def _unclear_note(unclear: set[str]) -> str | None:
    if not unclear:
        return None
    names = ", ".join(sorted(unclear))
    return (f"Posted. {names} fits more than one person, so nobody was mentioned there. "
            "Edit the comment and use their email address after the @.")


@router.post("/p/{project_id}/comments/{comment_id}/edit")
async def comment_edit(project_id: uuid.UUID, comment_id: uuid.UUID, request: Request, user: User = WebUser,
                       db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    c = _comment(db, p, comment_id)
    t = comments.target_of(db, c)
    _can_write(request, db, ws)
    try:
        unclear = comments.edit(db, p, user, c, str((await request.form()).get("body", "")))
    except comments.CommentError as e:
        return _redirect(f"{t.url}#c-{c.id}", str(e))
    db.commit()
    return _redirect(f"{t.url}#c-{c.id}", _unclear_note(unclear) or "Comment saved.")


@router.post("/p/{project_id}/comments/{comment_id}/delete")
async def comment_delete(project_id: uuid.UUID, comment_id: uuid.UUID, request: Request, user: User = WebUser,
                         db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    c = _comment(db, p, comment_id)
    if not comments.can_delete(c, user, getattr(request.state, "role", None)):
        raise HTTPException(403, "only the person who wrote a comment, or a workspace owner, can delete it")
    t = comments.target_of(db, c)
    if c.author_id != user.id:
        audit.record(db, "comment.deleted", request=request, actor=user, workspace_id=ws.id,
                     target=t.label, project=p.name)
    back = f"{t.url}#c-{c.parent_id}" if c.parent_id else f"{t.url}#comments"
    comments.remove(db, c)
    db.commit()
    return _redirect(back, "Comment deleted.")


# --- one highlight and its discussion --------------------------------------------------------------

@router.get("/p/{project_id}/h/{highlight_id}", response_class=HTMLResponse)
def highlight_page(project_id: uuid.UUID, highlight_id: uuid.UUID, request: Request, user: User = WebUser,
                   db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id != p.id:
        raise HTTPException(404, "highlight not found")
    tr = db.get(Transcript, h.transcript_id) if h.transcript_id else None
    t = comments.target(db, p, "highlight", h.id)
    from app import collections_web, research_collections
    return _render(request, "highlight.html", ws=ws, project=p, h=h, tr=tr,
                   tags=services.tags_for_project(db, p), talk=discussion(request, db, p, ws, t, user),
                   collect=collections_web.picker(request, db, ws), in_collections=research_collections.of_highlight(db, h.id))


# --- the inbox ----------------------------------------------------------------------------------------

@router.get("/inbox", response_class=HTMLResponse)
def inbox(request: Request, unread: str = "", user: User = WebUser, db: Session = SessionDep):
    only = unread == "1"
    total_unread = comments.unread_count(db, user)
    page = _page_of(request, total_unread if only else comments.inbox_size(db, user), comments.INBOX_PAGE)
    items, total = comments.inbox(db, user, unread_only=only, page=page)
    return _render(request, "inbox.html", items=items, total=total, unread=total_unread, only=only,
                   pager=_pager(request, page, total, len(items), comments.INBOX_PAGE))


@router.get("/inbox/{note_id}")
def inbox_open(note_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    to = comments.open_note(db, user, note_id)
    if to is None:
        raise HTTPException(404, "not found")
    db.commit()
    return _redirect(to)


@router.post("/inbox/read")
def inbox_read_all(request: Request, user: User = WebUser, db: Session = SessionDep):
    n = comments.mark_all_read(db, user)
    db.commit()
    return _redirect("/inbox", "Nothing new." if not n else "Marked all as read.")

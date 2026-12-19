"""Comments, @mentions and the in-app notification inbox.

Anyone who can see a project can comment on its highlights, interviews, reports and decision notes, and reply to a
comment (one level of replies: a reply to a reply joins the same thread). Viewers can comment too: discussing research
is how a product manager or a developer takes part without changing it. Typing @ and a person's name or email address
mentions them; only workspace members who can see the project can be mentioned.

The inbox (/inbox) lists, for each person: mentions of them, replies to threads they wrote in, decision notes they
were made the owner of, and the lines workspace automations add (app/automations.py: an urgent tag, a published
report, a review task). It only ever shows lines for projects the person can still see, so leaving a workspace, or a
project becoming private, takes those lines out of view. Each new line is emailed too, when the person wants that
(app/notify_email.py); the weekly digest is app/digest.py.

Plans (app/billing): the "comments" feature is on Team and Business (and in the trial); self-hosted installs have it.
When a plan no longer includes it, existing comments stay readable and can still be deleted; only writing or editing
is refused. The inbox stays readable on every plan.

A comment goes with what it is on (database cascade), and with its project. When a comment that has replies is
deleted, its row stays with an empty body so the replies still read in order.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from markupsafe import Markup, escape
from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session

from app import auth, notify_email
from app.models import (Comment, CommentMention, Decision, Highlight, Notification, Project, ProjectMember, Report,
                        SecurityAlert,
                        Tag, Transcript, User, Workspace, WorkspaceMember)

FEATURE = "comments"
BODY_MAX = 5_000
THREAD_MAX = 500          # comments on one thing, replies included
INBOX_PAGE = 50

# what a comment can be on -> (model, the Comment column that points at it)
TARGETS = {
    "highlight": (Highlight, "highlight_id"),
    "transcript": (Transcript, "transcript_id"),
    "report": (Report, "report_id"),
    "decision": (Decision, "decision_id"),
}
PATHS = {"transcript": "t", "report": "r", "decision": "d"}
KIND_WORDS = {"highlight": "a highlight", "transcript": "the interview", "report": "the report",
              "decision": "the decision note"}


class CommentError(ValueError):
    """Something a person asked for that can't be done; the message says why in plain words."""


def now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(body: str | None) -> str:
    body = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        raise CommentError("Write something first.")
    if len(body) > BODY_MAX:
        raise CommentError(f"A comment can be up to {BODY_MAX:,} characters.")
    return body


# --- what a comment is on --------------------------------------------------------------------------

@dataclass
class Target:
    kind: str
    id: uuid.UUID
    project_id: uuid.UUID
    label: str     # "the report “Onboarding study”", "a highlight: “Setup took three weeks”"
    url: str       # the page that shows its discussion

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"


def _short(text: str, most: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _url(kind: str, project_id: uuid.UUID, target_id: uuid.UUID) -> str:
    if kind == "highlight":
        return f"/p/{project_id}/h/{target_id}"
    return f"/p/{project_id}/{PATHS[kind]}/{target_id}"


def _label(kind: str, obj) -> str:
    if kind == "highlight":
        return f"a highlight: “{_short(obj.text, 60)}”"
    return f"{KIND_WORDS[kind]} “{_short(obj.title, 60)}”"


def target(db: Session, project: Project, kind: str, target_id: uuid.UUID) -> Target:
    """The thing ``kind``/``target_id`` names, if it is in ``project``; LookupError if not (a 404 for the caller)."""
    if kind not in TARGETS:
        raise LookupError(kind)
    obj = db.get(TARGETS[kind][0], target_id)
    if obj is None or obj.project_id != project.id:
        raise LookupError(kind)
    return Target(kind, obj.id, project.id, _label(kind, obj), _url(kind, project.id, obj.id))


def parse_key(raw: str) -> tuple[str, uuid.UUID]:
    """'decision:<uuid>' from a form -> ('decision', UUID). LookupError if it isn't one."""
    kind, _, rest = (raw or "").partition(":")
    try:
        return kind, uuid.UUID(rest)
    except ValueError:
        raise LookupError(raw) from None


def target_of(db: Session, c: Comment) -> Target:
    for kind, (model, col) in TARGETS.items():
        if (tid := getattr(c, col)) is not None:
            obj = db.get(model, tid)
            return Target(kind, tid, c.project_id, _label(kind, obj), _url(kind, c.project_id, tid))
    raise LookupError(c.id)


# --- who can be mentioned ----------------------------------------------------------------------------

def people(db: Session, project: Project) -> list[User]:
    """Workspace members who can see the project: the only people a comment there can mention."""
    rows = db.execute(select(User, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                      .where(WorkspaceMember.workspace_id == project.workspace_id)
                      .order_by(func.lower(func.coalesce(User.name, User.email)))).all()
    return [u for u, role in rows if auth.can_see_project(db, u, project, role)]


def handle(u: User, everyone: list[User]) -> str:
    """What to type after @ for this person: their name, or their email address when someone else has that name."""
    if u.name and sum(1 for o in everyone if o.name and o.name.lower() == u.name.lower()) == 1:
        return u.name
    return u.email


def _names(u: User) -> list[str]:
    out = [u.email]
    if u.name and len(u.name.strip()) >= 2:
        out.append(u.name.strip())
    local = u.email.split("@", 1)[0]
    if len(local) >= 2:
        out.append(local)
    return out


def _spans(body: str, who: list[User]) -> tuple[list[tuple[int, int, User]], set[str]]:
    """Where ``body`` mentions someone in ``who``: (start, end, user) without overlaps, the longest name winning; and
    the names typed that fit more than one person (left unmentioned, so nobody is told by mistake)."""
    found: dict[tuple[int, int], set[uuid.UUID]] = {}
    users = {u.id: u for u in who}
    for u in who:
        for name in _names(u):
            pat = re.compile("@" + re.escape(name) + r"(?!\w|[@-]|\.\w)", re.IGNORECASE)
            for m in pat.finditer(body):
                found.setdefault((m.start(), m.end()), set()).add(u.id)
    taken: list[tuple[int, int, User]] = []
    occupied: list[tuple[int, int]] = []
    unclear: set[str] = set()
    for (s, e), ids in sorted(found.items(), key=lambda kv: (-(kv[0][1] - kv[0][0]), kv[0][0])):
        if any(s < oe and os < e for os, oe in occupied):
            continue
        occupied.append((s, e))
        if len(ids) > 1:
            unclear.add(body[s:e])
            continue
        taken.append((s, e, users[next(iter(ids))]))
    return sorted(taken, key=lambda t: t[0]), unclear


def mentions_in(body: str, who: list[User]) -> tuple[list[User], set[str]]:
    spans, unclear = _spans(body, who)
    seen: dict[uuid.UUID, User] = {}
    for _, _, u in spans:
        seen.setdefault(u.id, u)
    return list(seen.values()), unclear


def render(body: str, mentioned: list[User]) -> Markup:
    """The comment as safe HTML, with mentions of the people it mentioned marked. Line breaks are kept by CSS."""
    spans, _ = _spans(body, mentioned)
    out, at = [], 0
    for s, e, u in spans:
        out.append(escape(body[at:s]))
        out.append(Markup('<span class="mention" title="{}">{}</span>').format(u.email, body[s:e]))
        at = e
    out.append(escape(body[at:]))
    return Markup("").join(out)


# --- writing ---------------------------------------------------------------------------------------

def _notify(db: Session, user_id: uuid.UUID, project_id: uuid.UUID, kind: str, actor: User | None, *,
            comment_id: uuid.UUID | None = None, decision_id: uuid.UUID | None = None,
            actor_id: uuid.UUID | None = None, **points) -> None:
    """Add a line to someone's inbox. ``points`` are the automation kinds' highlight_id, report_id, tag_id and
    transcript_ids (app/automations.py)."""
    n = Notification(user_id=user_id, project_id=project_id, kind=kind, comment_id=comment_id,
                     decision_id=decision_id, actor_id=actor.id if actor else actor_id, **points)
    db.add(n)
    db.flush()
    notify_email.on_notification(db, n)  # an email too, if they want one and email is set up


def _thread_people(db: Session, top: Comment) -> set[uuid.UUID]:
    """Who wrote the top comment of a thread or any reply in it."""
    ids = {top.author_id} | set(db.scalars(select(Comment.author_id).where(Comment.parent_id == top.id)))
    return {i for i in ids if i is not None}


def add(db: Session, project: Project, user: User, t: Target, body: str, *, parent_id: uuid.UUID | None = None,
        also: list[uuid.UUID] = ()) -> tuple[Comment, set[str]]:
    """Write a comment (or a reply) on ``t``. ``also`` are people picked from the menu, mentioned even if their name
    isn't typed (their @name is put in front). Returns the comment and any typed names that fit several people."""
    body = _clean(body)
    col = TARGETS[t.kind][1]
    if db.scalar(select(func.count()).select_from(Comment).where(getattr(Comment, col) == t.id)) >= THREAD_MAX:
        raise CommentError(f"This already has {THREAD_MAX} comments. Start the discussion on a report or decision "
                           "note instead.")
    top = None
    if parent_id is not None:
        top = db.get(Comment, parent_id)
        if top is None or getattr(top, col) != t.id:
            raise CommentError("The comment you replied to has been deleted.")
        if top.parent_id is not None:
            top = db.get(Comment, top.parent_id)
    everyone = people(db, project)
    picked = [u for u in everyone if u.id in set(also)]
    typed, unclear = mentions_in(body, everyone)
    missing = [u for u in picked if u.id not in {m.id for m in typed}]
    if missing:
        body = _clean(" ".join("@" + handle(u, everyone) for u in missing) + " " + body)
        typed, unclear = mentions_in(body, everyone)
    c = Comment(project_id=project.id, parent_id=top.id if top else None, author_id=user.id, body=body,
                **{col: t.id})
    db.add(c)
    db.flush()
    mentioned = {u.id for u in typed if u.id != user.id}
    for uid in {u.id for u in typed}:
        db.add(CommentMention(comment_id=c.id, user_id=uid))
    for uid in mentioned:
        _notify(db, uid, project.id, "mention", user, comment_id=c.id)
    if top is not None:
        visible = {u.id for u in everyone}
        for uid in _thread_people(db, top) - mentioned - {user.id}:
            if uid in visible:
                _notify(db, uid, project.id, "reply", user, comment_id=c.id)
    return c, unclear


def edit(db: Session, project: Project, user: User, c: Comment, body: str) -> set[str]:
    """Change your own comment. People newly mentioned are told; nobody is told twice."""
    if c.author_id != user.id or c.deleted_at is not None:
        raise CommentError("Only the person who wrote a comment can change it.")
    body = _clean(body)
    everyone = people(db, project)
    typed, unclear = mentions_in(body, everyone)
    before = set(db.scalars(select(CommentMention.user_id).where(CommentMention.comment_id == c.id)))
    now_ids = {u.id for u in typed}
    db.execute(delete(CommentMention).where(CommentMention.comment_id == c.id,
                                            CommentMention.user_id.notin_(now_ids)))
    told = set(db.scalars(select(Notification.user_id).where(Notification.comment_id == c.id)))
    for uid in now_ids - before:
        db.add(CommentMention(comment_id=c.id, user_id=uid))
        if uid != user.id and uid not in told:
            _notify(db, uid, project.id, "mention", user, comment_id=c.id)
    c.body, c.edited_at = body, now()
    return unclear


def can_delete(c: Comment, user: User, role: str | None) -> bool:
    return c.author_id == user.id or role == "owner"


def remove(db: Session, c: Comment) -> None:
    """Delete a comment. One with replies keeps an empty row so the thread still reads; its inbox lines go."""
    db.execute(delete(Notification).where(Notification.comment_id == c.id))
    db.execute(delete(CommentMention).where(CommentMention.comment_id == c.id))
    has_replies = db.scalar(select(exists().where(Comment.parent_id == c.id)))
    if has_replies:
        c.body, c.deleted_at = "", now()
        return
    parent = db.get(Comment, c.parent_id) if c.parent_id else None
    db.delete(c)
    db.flush()
    # a deleted top comment whose last reply just went has nothing left to hold together
    if parent is not None and parent.deleted_at is not None and not db.scalar(
            select(exists().where(Comment.parent_id == parent.id))):
        db.delete(parent)


def notify_owner(db: Session, d: Decision, owner_id: uuid.UUID | None, actor: User) -> None:
    """Tell someone they were made a decision note's owner (not when they picked themselves)."""
    if owner_id is None or owner_id == actor.id:
        return
    _notify(db, owner_id, d.project_id, "assigned", actor, decision_id=d.id)


# --- reading ---------------------------------------------------------------------------------------

@dataclass
class CommentView:
    c: Comment
    author: str
    html: Markup
    mine: bool
    can_delete: bool
    replies: list["CommentView"] = field(default_factory=list)

    @property
    def deleted(self) -> bool:
        return self.c.deleted_at is not None


FORMER = "Former member"


def _authors(db: Session, ids) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i is not None}
    return {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _mentioned(db: Session, comment_ids) -> dict[uuid.UUID, list[User]]:
    out: dict[uuid.UUID, list[User]] = {}
    if not comment_ids:
        return out
    for cid, u in db.execute(select(CommentMention.comment_id, User).join(User, User.id == CommentMention.user_id)
                             .where(CommentMention.comment_id.in_(list(comment_ids)))):
        out.setdefault(cid, []).append(u)
    return out


def thread(db: Session, t: Target, user: User, role: str | None) -> list[CommentView]:
    """Every comment on ``t``, oldest first, replies under their comment."""
    rows = db.scalars(select(Comment).where(getattr(Comment, TARGETS[t.kind][1]) == t.id)
                      .order_by(Comment.created_at, Comment.id)).all()
    authors = _authors(db, [c.author_id for c in rows])
    mentioned = _mentioned(db, [c.id for c in rows])
    views: dict[uuid.UUID, CommentView] = {}
    top: list[CommentView] = []
    for c in rows:
        a = authors.get(c.author_id)
        v = CommentView(c, a.display_name if a else (c.author_name or FORMER), render(c.body, mentioned.get(c.id, [])),
                        mine=c.author_id == user.id, can_delete=can_delete(c, user, role))
        views[c.id] = v
        if c.parent_id is None:
            top.append(v)
        elif c.parent_id in views:
            views[c.parent_id].replies.append(v)
    return top


def count(views: list[CommentView]) -> int:
    return sum((0 if v.deleted else 1) + len(v.replies) for v in views)


def counts(db: Session, kind: str, ids) -> dict[uuid.UUID, int]:
    """Comments (not deleted) on each of these things, for "Comments 3" links in lists."""
    ids = list(ids)
    if not ids:
        return {}
    col = getattr(Comment, TARGETS[kind][1])
    return dict(db.execute(select(col, func.count()).where(col.in_(ids), Comment.deleted_at.is_(None))
                           .group_by(col)).all())


def _visible(user: User):
    """Notifications of ``user`` on projects they can still see (member of the workspace, and the project is
    shared, or they own the workspace, or they are on the private project). A workspace that requires two-factor
    sign-in (app/workspace_rules.py) is left out until the user has it on, like every other page."""
    user_id = user.id
    projects = (select(Project.id).join(WorkspaceMember, and_(WorkspaceMember.workspace_id == Project.workspace_id,
                                                              WorkspaceMember.user_id == user_id))
                .where(or_(Project.private.is_(False), WorkspaceMember.role == "owner",
                           exists().where(ProjectMember.project_id == Project.id, ProjectMember.user_id == user_id))))
    # Security alerts (app/security_alerts.py) are for the owners of their workspace, while they stay owners.
    owned = select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id,
                                                       WorkspaceMember.role == "owner")
    if not auth._two_factor_on(user):
        projects = projects.join(Workspace, Workspace.id == Project.workspace_id).where(
            Workspace.require_two_factor.is_(False))
        owned = owned.join(Workspace, Workspace.id == WorkspaceMember.workspace_id).where(
            Workspace.require_two_factor.is_(False))
    alerts = select(SecurityAlert.id).where(SecurityAlert.workspace_id.in_(owned))
    return and_(Notification.user_id == user_id,
                or_(Notification.project_id.in_(projects), Notification.alert_id.in_(alerts)))


def unread_count(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(Notification)
                     .where(_visible(user), Notification.read_at.is_(None))) or 0


def inbox_size(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(Notification).where(_visible(user))) or 0


@dataclass
class NoteView:
    n: Notification
    who: str
    text: str        # "Ana Kim mentioned you on the report “Onboarding”"
    where: str       # the project's name
    preview: str     # the comment's words, shortened ("" for an owner change)
    url: str
    links: list[tuple[str, str]] = field(default_factory=list)  # a review task's interviews: (title, url)

    @property
    def unread(self) -> bool:
        return self.n.read_at is None


def inbox(db: Session, user: User, *, unread_only: bool = False, page: int = 1) -> tuple[list[NoteView], int]:
    q = select(Notification).where(_visible(user))
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(Notification.created_at.desc(), Notification.id.desc())
                      .offset((page - 1) * INBOX_PAGE).limit(INBOX_PAGE)).all()
    actors = _authors(db, [n.actor_id for n in rows])
    projects = {p.id: p for p in db.scalars(select(Project).where(
        Project.id.in_({n.project_id for n in rows if n.project_id})))}
    out = []
    for n in rows:
        a = actors.get(n.actor_id)
        who = a.display_name if a else FORMER
        if n.kind == "security":
            from app import security_alerts
            text, where, url = security_alerts.note_parts(db, n)
            out.append(NoteView(n, who, text, where, "", url))
        elif n.kind in AUTOMATION_KINDS:
            out.append(_automation_view(db, n, who, projects[n.project_id].name))
        elif n.comment_id:
            c = db.get(Comment, n.comment_id)
            t = target_of(db, c)
            if n.kind == "client":  # a client's comment from a portal (app/portals.py)
                who, text = c.author_name or "A client", f"{c.author_name or 'A client'} commented on {t.label}"
            else:
                text = f"{who} {'mentioned you on' if n.kind == 'mention' else 'replied on'} {t.label}"
            out.append(NoteView(n, who, text, projects[n.project_id].name, _short(c.body, 200), f"{t.url}#c-{c.id}"))
        else:
            d = db.get(Decision, n.decision_id)
            out.append(NoteView(n, who, f"{who} made you the owner of the decision note “{_short(d.title, 60)}”",
                                projects[n.project_id].name, "", f"/p/{d.project_id}/d/{d.id}#status"))
    return out, total


AUTOMATION_KINDS = ("urgent", "published", "review")  # inbox lines added by app/automations.py


def _automation_url(n: Notification) -> str:
    if n.kind == "urgent":
        return f"/p/{n.project_id}/h/{n.highlight_id}"
    if n.kind == "published":
        return f"/p/{n.project_id}/r/{n.report_id}"
    return f"/p/{n.project_id}/highlights?tag={n.tag_id}"


def _automation_view(db: Session, n: Notification, who: str, where: str) -> NoteView:
    url = _automation_url(n)
    if n.kind == "urgent":
        tag, h = db.get(Tag, n.tag_id), db.get(Highlight, n.highlight_id)
        return NoteView(n, who, f"A highlight was tagged {tag.name}", where, _short(h.text, 200), url)
    if n.kind == "published":
        r = db.get(Report, n.report_id)
        return NoteView(n, who, f"{who} marked the report “{_short(r.title, 60)}” published", where, "", url)
    tag = db.get(Tag, n.tag_id)
    ids = list(n.transcript_ids or [])
    titles = dict(db.execute(select(Transcript.id, Transcript.title).where(Transcript.id.in_(ids))).all()) if ids else {}
    links = [(titles[i], f"/p/{n.project_id}/t/{i}") for i in ids if i in titles]  # interviews since deleted drop out
    return NoteView(n, who, f"Review task: {tag.name} now comes up in {len(ids)} interviews", where,
                    "Read them together and decide whether it's a theme.", url, links)


def open_note(db: Session, user: User, note_id: uuid.UUID) -> str | None:
    """Mark one of ``user``'s notifications read and return where it points (None if it isn't theirs to see)."""
    n = db.scalar(select(Notification).where(_visible(user), Notification.id == note_id))
    if n is None:
        return None
    n.read_at = n.read_at or now()
    if n.kind == "security":
        from app import security_alerts
        return security_alerts.note_parts(db, n)[2]
    if n.kind in AUTOMATION_KINDS:
        return _automation_url(n)
    if n.comment_id:
        c = db.get(Comment, n.comment_id)
        return f"{target_of(db, c).url}#c-{c.id}"
    return f"/p/{n.project_id}/d/{n.decision_id}#status"


def mark_all_read(db: Session, user: User) -> int:
    r = db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
                   .values(read_at=now()))
    return r.rowcount or 0


# --- export ----------------------------------------------------------------------------------------

def export_rows(db: Session, project_id: uuid.UUID) -> list[dict]:
    """The project's comments for the workspace export: what each is on, who wrote it, when, and its words."""
    rows = db.scalars(select(Comment).where(Comment.project_id == project_id)
                      .order_by(Comment.created_at, Comment.id)).all()
    authors = _authors(db, [c.author_id for c in rows])
    out = []
    for c in rows:
        kind = next(k for k, (_, col) in TARGETS.items() if getattr(c, col) is not None)
        a = authors.get(c.author_id)
        out.append({"id": c.id, "on": kind, "on_id": getattr(c, TARGETS[kind][1]), "reply_to": c.parent_id,
                    "author": a.email if a else None, "body": c.body, "created_at": c.created_at,
                    "edited_at": c.edited_at, "deleted": c.deleted_at is not None})
    return out

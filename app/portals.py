"""Client research portals (master plan step 78, plan feature ``client_portals``, Business).

An agency workspace publishes reports to a client. Rules, each checked here:
- A workspace owner makes a portal for a client, invites the client's people by email and publishes chosen
  reports to it. Portal people are not users of the server: they have no password, no workspace membership and
  no API token. They sign in with a one-time link emailed to them (or handed over by the owner, shown once), and
  their session cookie (``vaundro_portal``, path ``/portal``) is never sent to, or read by, any other route. So a
  portal person can't reach transcripts, projects, search, AI, the API or MCP: those only know users.
- They see only the reports live in their portal, as the shared-report page shows them (participants as
  "Participant 1", interviews as "Interview S1"), and nothing about the workspace behind them.
- While the workspace needs approval before publishing (app/report_review.py), a report can't be published
  unapproved, and a published report that goes back to review is held until it is approved again.
- They can comment on a published report. The comment is an ordinary comment on the report (``author_name`` is
  their name and the portal's, ``portal_id`` the portal), so the team discusses it in the report's thread, it
  is exported with the report, and it lands in the inbox of the portal's maker, whoever published the report
  and the workspace's owners. A portal person sees only their own portal's comments.
- Revoking a portal, a person or an item takes effect on the next request. Deleting a report (or its project)
  revokes its items first, so restoring it from the recycle bin never brings access back. A plan that no longer
  includes portals closes them all at once (nothing is revoked; they open again with the plan).
- Every view is logged in ``portal_views``; the owners' portal page shows the log.
"""
from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app import auth, billing, comments, mail
from app.config import get_settings
from app.models import (Comment, Portal, PortalItem, PortalPerson, PortalSession, PortalView, Project, Report,
                        User, Workspace, WorkspaceMember)

FEATURE = "client_portals"
COOKIE = "vaundro_portal"
SESSION_HOURS = 12
INVITE_DAYS = 7
LINK_MINUTES = 30
NAME_MAX = 120
PEOPLE_MAX = 50


class PortalError(ValueError):
    """Something that can't be done; the message says why in plain words."""


def now() -> datetime:
    return datetime.now(timezone.utc)


def problem(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> str | None:
    return billing.feature_problem(db, ws, FEATURE, st)


# --- owners: portals, people, items -----------------------------------------------------------------------

def create(db: Session, ws: Workspace, name: str, user: User) -> Portal:
    name = " ".join((name or "").split())
    if not name or len(name) > NAME_MAX:
        raise PortalError(f"Give the portal the client's name, up to {NAME_MAX} characters.")
    p = Portal(workspace_id=ws.id, name=name, created_by=user.id)
    db.add(p)
    db.flush()
    return p


def get(db: Session, ws: Workspace, portal_id: uuid.UUID) -> Portal | None:
    p = db.get(Portal, portal_id)
    return p if p is not None and p.workspace_id == ws.id else None


def for_workspace(db: Session, ws: Workspace) -> list[Portal]:
    return list(db.scalars(select(Portal).where(Portal.workspace_id == ws.id)
                           .order_by(Portal.revoked_at.is_not(None), Portal.name)))


def revoke(db: Session, portal: Portal, user: User) -> bool:
    if portal.revoked_at is not None:
        return False
    portal.revoked_at, portal.revoked_by = now(), user.id
    db.execute(delete(PortalSession).where(PortalSession.person_id.in_(
        select(PortalPerson.id).where(PortalPerson.portal_id == portal.id))))
    return True


def _new_link(person: PortalPerson, minutes: int) -> str:
    raw = secrets.token_urlsafe(24)
    person.login_hash, person.login_expires_at = auth.sha256(raw), now() + timedelta(minutes=minutes)
    return raw


def invite(db: Session, portal: Portal, email: str, name: str, user: User) -> tuple[PortalPerson, str]:
    """Add a person and give them a sign-in link (valid INVITE_DAYS). Returns the person and the link's token."""
    if portal.revoked_at is not None:
        raise PortalError("This portal is closed.")
    email = auth.normalize_email(email)
    if not auth.valid_email(email):
        raise PortalError("Enter a valid email address.")
    name = " ".join((name or "").split())[:NAME_MAX]
    live = list(db.scalars(select(PortalPerson).where(PortalPerson.portal_id == portal.id,
                                                      PortalPerson.revoked_at.is_(None))))
    if any(p.email == email for p in live):
        raise PortalError("That person is already in this portal. Send them a new sign-in link instead.")
    if len(live) >= PEOPLE_MAX:
        raise PortalError(f"A portal can have up to {PEOPLE_MAX} people.")
    person = PortalPerson(portal_id=portal.id, email=email, name=name, invited_by=user.id)
    db.add(person)
    raw = _new_link(person, INVITE_DAYS * 24 * 60)
    db.flush()
    _mail_link(db, portal, person, raw, invited_by=user)
    return person, raw


def resend(db: Session, portal: Portal, person: PortalPerson, user: User) -> str:
    if portal.revoked_at is not None or person.revoked_at is not None:
        raise PortalError("This person can't sign in to the portal any more.")
    raw = _new_link(person, INVITE_DAYS * 24 * 60)
    _mail_link(db, portal, person, raw, invited_by=user)
    return raw


def person(db: Session, portal: Portal, person_id: uuid.UUID) -> PortalPerson | None:
    p = db.get(PortalPerson, person_id)
    return p if p is not None and p.portal_id == portal.id else None


def remove_person(db: Session, person: PortalPerson) -> bool:
    if person.revoked_at is not None:
        return False
    person.revoked_at, person.login_hash, person.login_expires_at = now(), None, None
    db.execute(delete(PortalSession).where(PortalSession.person_id == person.id))
    return True


def people(db: Session, portal: Portal) -> list[PortalPerson]:
    return list(db.scalars(select(PortalPerson).where(PortalPerson.portal_id == portal.id)
                           .order_by(PortalPerson.revoked_at.is_not(None), PortalPerson.email)))


def publish(db: Session, ws: Workspace, portal: Portal, report: Report, user: User,
            st: billing.PlanState | None = None) -> PortalItem:
    if portal.revoked_at is not None:
        raise PortalError("This portal is closed.")
    if db.scalar(select(Project.workspace_id).where(Project.id == report.project_id)) != ws.id:
        raise PortalError("Pick a report from this workspace.")
    from app import report_review
    if why := report_review.blocked(db, ws, report, st):
        raise PortalError(why)
    if db.scalar(select(PortalItem.id).where(PortalItem.portal_id == portal.id, PortalItem.report_id == report.id,
                                             PortalItem.revoked_at.is_(None))):
        raise PortalError("That report is already in this portal.")
    item = PortalItem(portal_id=portal.id, report_id=report.id, published_by=user.id)
    db.add(item)
    db.flush()
    return item


def item(db: Session, portal: Portal, item_id: uuid.UUID) -> PortalItem | None:
    i = db.get(PortalItem, item_id)
    return i if i is not None and i.portal_id == portal.id else None


def unpublish(db: Session, item: PortalItem, reason: str = "owner") -> bool:
    if item.revoked_at is not None:
        return False
    item.revoked_at, item.revoked_reason = now(), reason
    return True


def _unpublish_where(db: Session, *conds) -> int:
    res = db.execute(update(PortalItem).where(PortalItem.revoked_at.is_(None), *conds)
                     .values(revoked_at=now(), revoked_reason="deleted").execution_options(synchronize_session=False))
    return res.rowcount or 0


def report_deleted(db: Session, report: Report) -> int:
    """Take a report out of every portal before it goes to the recycle bin."""
    return _unpublish_where(db, PortalItem.report_id == report.id)


def project_deleted(db: Session, project_id) -> int:
    return _unpublish_where(db, PortalItem.report_id.in_(select(Report.id).where(Report.project_id == project_id)))


@dataclass
class ItemRow:
    item: PortalItem
    report: Report


def items(db: Session, portal: Portal, live_only: bool = False) -> list[ItemRow]:
    q = (select(PortalItem, Report).join(Report, Report.id == PortalItem.report_id)
         .where(PortalItem.portal_id == portal.id)
         .order_by(PortalItem.revoked_at.is_not(None), PortalItem.published_at.desc()))
    if live_only:
        q = q.where(PortalItem.revoked_at.is_(None))
    return [ItemRow(i, r) for i, r in db.execute(q).all()]


def views(db: Session, portal: Portal, limit: int = 100) -> list[tuple[PortalView, str, str]]:
    """The newest views: (view, person's email, report title)."""
    rows = db.execute(select(PortalView, PortalPerson.email, Report.title)
                      .outerjoin(PortalPerson, PortalPerson.id == PortalView.person_id)
                      .outerjoin(Report, Report.id == PortalView.report_id)
                      .where(PortalView.portal_id == portal.id)
                      .order_by(PortalView.viewed_at.desc(), PortalView.id.desc()).limit(limit)).all()
    return [(v, email or "A removed person", title or "A deleted report") for v, email, title in rows]


def reports_to_publish(db: Session, ws: Workspace) -> list[tuple[Report, str]]:
    return [(r, pname) for r, pname in db.execute(
        select(Report, Project.name).join(Project, Project.id == Report.project_id)
        .where(Project.workspace_id == ws.id).order_by(Project.name, Report.title)).all()]


# --- signing in -------------------------------------------------------------------------------------------

def _mail_link(db: Session, portal: Portal, person: PortalPerson, raw: str, invited_by: User | None = None) -> None:
    if not mail.enabled():
        return
    ws = db.get(Workspace, portal.workspace_id)
    name = get_settings().app_name
    if invited_by is not None:
        intro = (f"{invited_by.display_name} at {ws.name} invited you to read the research they share with "
                 f"{portal.name} on {name}.")
        valid = f"The link works once and for {INVITE_DAYS} days."
    else:
        intro = f"Here is your link to sign in to the {portal.name} research portal on {name}."
        valid = f"The link works once and for {LINK_MINUTES} minutes."
    body = f"""Hi {person.name or ''},

{intro}

Sign in here:
{mail.link(f"/portal/signin/{raw}")}

{valid} After that, you can ask for a new one at {mail.link("/portal/login")}.
If you weren't expecting this, you can ignore it.
""".replace("Hi ,", "Hi,")
    mail.queue(db, person.email, f"Research from {ws.name}" if invited_by else f"Sign in to {portal.name}", body)


def request_link(db: Session, email: str) -> int:
    """Email a fresh sign-in link to each live portal person with this address. The page answers the same
    whatever this returns, so it can't be used to find out who is a client of whom."""
    email = auth.normalize_email(email)
    n = 0
    for person, portal in db.execute(select(PortalPerson, Portal).join(Portal, Portal.id == PortalPerson.portal_id)
                                     .where(PortalPerson.email == email, PortalPerson.revoked_at.is_(None),
                                            Portal.revoked_at.is_(None))).all():
        _mail_link(db, portal, person, _new_link(person, LINK_MINUTES))
        n += 1
    return n


def link_person(db: Session, raw: str) -> PortalPerson | None:
    """The person a sign-in link is for, if it still works."""
    if not raw or len(raw) > 100:
        return None
    p = db.scalar(select(PortalPerson).where(PortalPerson.login_hash == auth.sha256(raw)))
    if p is None or p.revoked_at is not None or p.login_expires_at is None or p.login_expires_at <= now():
        return None
    portal = db.get(Portal, p.portal_id)
    return p if portal is not None and portal.revoked_at is None else None


def sign_in(db: Session, person: PortalPerson) -> str:
    """Use up the link and start a session. Returns the cookie's value. The caller commits."""
    person.login_hash, person.login_expires_at = None, None
    raw = secrets.token_urlsafe(32)
    db.add(PortalSession(token_hash=auth.sha256(raw), person_id=person.id,
                         expires_at=now() + timedelta(hours=SESSION_HOURS)))
    return raw


def sign_out(db: Session, raw: str | None) -> None:
    if raw:
        db.execute(delete(PortalSession).where(PortalSession.token_hash == auth.sha256(raw)))


@dataclass
class Visitor:
    person: PortalPerson
    portal: Portal
    ws: Workspace


def visitor(db: Session, raw: str | None) -> Visitor | None:
    """The portal person a cookie belongs to, if their session, place in the portal, the portal and the plan
    all still allow it."""
    if not raw or len(raw) > 100:
        return None
    s = db.get(PortalSession, auth.sha256(raw))
    if s is None or s.expires_at <= now():
        return None
    person = db.get(PortalPerson, s.person_id)
    portal = db.get(Portal, person.portal_id) if person else None
    if person is None or person.revoked_at is not None or portal is None or portal.revoked_at is not None:
        return None
    ws = db.get(Workspace, portal.workspace_id)
    if not billing.allows(db, ws, FEATURE):
        return None
    return Visitor(person, portal, ws)


# --- what a portal person sees ----------------------------------------------------------------------------

def readable(db: Session, v: Visitor) -> list[ItemRow]:
    """Live items whose report may be shown now (approved, where approval is on)."""
    from app import report_review
    return [row for row in items(db, v.portal, live_only=True) if not report_review.blocked(db, v.ws, row.report)]


def open_item(db: Session, v: Visitor, item_id: uuid.UUID) -> ItemRow | None:
    return next((row for row in readable(db, v) if row.item.id == item_id), None)


def record_view(db: Session, v: Visitor, row: ItemRow) -> None:
    db.add(PortalView(workspace_id=v.ws.id, portal_id=v.portal.id, item_id=row.item.id, report_id=row.report.id,
                      person_id=v.person.id))
    v.person.last_seen_at = now()


def thread(db: Session, v: Visitor, row: ItemRow) -> list[Comment]:
    return list(db.scalars(select(Comment).where(Comment.report_id == row.report.id,
                                                 Comment.portal_id == v.portal.id, Comment.deleted_at.is_(None))
                           .order_by(Comment.created_at, Comment.id)))


def comment(db: Session, v: Visitor, row: ItemRow, body: str) -> Comment:
    """A client's comment on a published report; it lands in the team's inbox. The caller commits."""
    body = comments._clean(body)
    if db.scalar(select(func.count()).select_from(Comment).where(Comment.report_id == row.report.id)) \
            >= comments.THREAD_MAX:
        raise comments.CommentError("This report can't take more comments.")
    who = v.person.name or v.person.email
    c = Comment(project_id=row.report.project_id, report_id=row.report.id, author_name=f"{who} ({v.portal.name})",
                portal_id=v.portal.id, body=body)
    db.add(c)
    db.flush()
    members = dict(db.execute(select(WorkspaceMember.user_id, WorkspaceMember.role)
                              .where(WorkspaceMember.workspace_id == v.ws.id)).all())
    to = {v.portal.created_by, row.item.published_by} | {u for u, role in members.items() if role == "owner"}
    for uid in to & set(members):  # only people still in the workspace
        comments._notify(db, uid, row.report.project_id, "client", None, comment_id=c.id)
    return c

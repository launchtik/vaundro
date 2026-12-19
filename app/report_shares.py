"""Links that share one report with people outside the workspace (master plan step 43).

Rules, each checked here and nowhere else:
- Sharing is the hosted plans' "report_sharing" feature (Team and Business; every self-hosted install), and off
  until a workspace owner turns it on (``workspaces.report_sharing``). Turning it off stops every link at once.
- Anyone who can edit the report (so can see its project, private or not) makes a link: an optional password, an
  optional expiry, and whether participant names show (off by default: "Participant 1", "Participant 2").
- Only the sha256 of a link's token is kept, so the link is shown once, when it is made. A lost link is revoked
  and made again.
- A link stops working when it is revoked (by its maker, an editor of the report or a workspace owner), when it
  expires, when an owner turns sharing off, when the report is deleted, or when the plan no longer includes
  sharing. A stopped link never starts again; a new one is made instead.
- After a move to a plan without sharing (or the end of a plan or trial), ``sweep`` revokes the workspace's links
  with the reason "plan" and tells its owners, by email when email is set up and on the report and sharing pages.
  Pages also refuse a link whose plan has lapsed before the sweep ran.
- Every view is logged (``report_share_views``: the link, the time and a visitor key, a keyed hash of the address
  and browser that counts repeat visits without keeping either). Editors see the log on the report's sharing page.
- The shared page shows the report's text, findings and quotes with their interview names and dates, and nothing
  else: no links into the workspace, no recordings, no comments, no transcripts. It is not indexed, not cached,
  and sends no referrer.
- While the workspace needs approval before sharing (app/report_review.py), a link opens only while its report is
  approved; a change sends the report back to review and the link waits until it is approved again.
- A password is checked with Argon2; 10 wrong tries lock the link for 15 minutes. A right password is remembered
  in a cookie for that link only, for 12 hours; it stops working when the link's password changes or it stops.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app import audit, auth, billing, mail
from app.config import get_settings
from app.models import Report, ReportShare, ReportShareView, User, Workspace

log = logging.getLogger(__name__)

FEATURE = "report_sharing"
MAX_LIVE_PER_REPORT = 20
EXPIRY_DAYS = (1, 7, 30, 90)
LOCK_AFTER = 10
LOCK_MINUTES = 15
COOKIE_HOURS = 12
LABEL_MAX = 120
PASSWORD_MIN = 8
REASONS = {"owner": "Revoked", "plan": "Stopped: the plan no longer includes sharing",
           "sharing_off": "Stopped: an owner turned sharing off", "deleted": "Stopped: the report was deleted"}

REVIEWING = "This report is being updated. The link works again once the new version is approved."

_fallback_key = secrets.token_bytes(32)


class ShareError(ValueError):
    """Something that can't be done; the message says why in plain words."""


def now() -> datetime:
    return datetime.now(timezone.utc)


def _key(purpose: bytes) -> bytes:
    secret = get_settings().secret_key
    base = secret.get_secret_value().encode() if secret else _fallback_key
    return hashlib.sha256(b"vaundro-share\0" + purpose + b"\0" + base).digest()


# --- whether a workspace can share ------------------------------------------------------------------------

def plan_allows(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> bool:
    return billing.allows(db, ws, FEATURE, st)


def problem(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> str | None:
    """Why links can't be made in ``ws`` right now (None if they can)."""
    if p := billing.feature_problem(db, ws, FEATURE, st):
        return p
    if not ws.report_sharing:
        return "Sharing reports outside the workspace is off. A workspace owner can turn it on in the workspace settings."
    return None


# --- making and stopping links ----------------------------------------------------------------------------

def create(db: Session, ws: Workspace, report: Report, user: User, *, label: str = "", password: str = "",
           days: int | None = None, show_names: bool = False, st: billing.PlanState | None = None
           ) -> tuple[ReportShare, str]:
    """A new link and its token (shown once). The caller commits."""
    if p := problem(db, ws, st):
        raise ShareError(p)
    from app import report_review
    if why := report_review.blocked(db, ws, report, st):
        raise ShareError(why)
    label = " ".join((label or "").split())
    if len(label) > LABEL_MAX:
        raise ShareError(f"Keep the name under {LABEL_MAX} characters.")
    if password and len(password) < PASSWORD_MIN:
        raise ShareError(f"Use at least {PASSWORD_MIN} characters for the password, or leave it empty.")
    if len(password) > 200:
        raise ShareError("That password is too long.")
    if days is not None and days not in EXPIRY_DAYS:
        raise ShareError("Pick one of the expiry choices.")
    live = db.scalar(select(func.count()).select_from(ReportShare).where(
        ReportShare.report_id == report.id, ReportShare.revoked_at.is_(None),
        or_(ReportShare.expires_at.is_(None), ReportShare.expires_at > now()))) or 0
    if live >= MAX_LIVE_PER_REPORT:
        raise ShareError(f"A report can have up to {MAX_LIVE_PER_REPORT} working links. Revoke one first.")
    raw = secrets.token_urlsafe(24)
    share = ReportShare(report_id=report.id, workspace_id=ws.id, token_hash=auth.sha256(raw), label=label,
                        password_hash=auth.hash_password(password) if password else None, show_names=show_names,
                        expires_at=now() + timedelta(days=days) if days else None, created_by=user.id)
    db.add(share)
    db.flush()
    return share, raw


def revoke(db: Session, share: ReportShare, user: User | None, reason: str = "owner") -> bool:
    """Stop a link for good. False if it had already stopped. The caller commits."""
    if share.revoked_at is not None:
        return False
    share.revoked_at, share.revoked_by, share.revoked_reason = now(), user.id if user else None, reason
    return True


def _revoke_where(db: Session, reason: str, *conds) -> int:
    res = db.execute(update(ReportShare).where(ReportShare.revoked_at.is_(None), *conds)
                     .values(revoked_at=now(), revoked_reason=reason).execution_options(synchronize_session=False))
    return res.rowcount or 0


def report_deleted(db: Session, report: Report) -> int:
    """Stop a report's links before it goes to the recycle bin, so restoring it never brings a link back."""
    return _revoke_where(db, "deleted", ReportShare.report_id == report.id)


def project_deleted(db: Session, project_id) -> int:
    """The same for every report of a project going to the recycle bin."""
    return _revoke_where(db, "deleted", ReportShare.report_id.in_(select(Report.id).where(Report.project_id == project_id)))


def set_sharing(db: Session, ws: Workspace, on: bool, user: User, request=None) -> int:
    """An owner turns sharing on or off. Off stops every working link. Returns how many links stopped."""
    stopped = 0
    if ws.report_sharing == on:
        return 0
    ws.report_sharing = on
    if not on:
        stopped = _revoke_where(db, "sharing_off", ReportShare.workspace_id == ws.id)
    audit.record(db, "report_sharing.turned_on" if on else "report_sharing.turned_off", request=request, actor=user,
                 workspace_id=ws.id, links_stopped=stopped or None)
    return stopped


def live_count(db: Session, ws_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(ReportShare).where(
        ReportShare.workspace_id == ws_id, ReportShare.revoked_at.is_(None))) or 0


def sweep(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> int:
    """If ``ws``'s plan no longer includes sharing, stop its working links and tell its owners. Safe to call often:
    it does nothing while the plan includes sharing or no link works. The caller commits."""
    if not live_count(db, ws.id) or plan_allows(db, ws, st):
        return 0
    n = _revoke_where(db, "plan", ReportShare.workspace_id == ws.id)
    if not n:
        return 0
    audit.record(db, "report_sharing.stopped_by_plan", actor_email=get_settings().app_name, workspace_id=ws.id,
                 links_stopped=n)
    _tell_owners(db, ws, n)
    return n


def sweep_all(db: Session) -> int:
    """``sweep`` every workspace that has a working link (the hourly billing check runs this)."""
    total = 0
    for ws in db.scalars(select(Workspace).where(Workspace.id.in_(
            select(ReportShare.workspace_id).where(ReportShare.revoked_at.is_(None)).distinct()))):
        total += sweep(db, ws)
    return total


def _tell_owners(db: Session, ws: Workspace, n: int) -> None:
    if not mail.enabled():
        return
    from app.billing import notices
    name = get_settings().app_name
    links = "1 link" if n == 1 else f"{n} links"
    body = f"""Hi,

The plan for {ws.name} on {name} no longer includes sharing reports outside the workspace, so {links} to
reports stopped working. Anyone who opens them now sees that the report is no longer shared.

Nothing was deleted: the reports are still in the workspace. Links that stopped don't start again; after a
change to a plan with sharing, editors can make new ones. Plans are here:
{mail.link(f"/w/{ws.slug}/billing")}

You're getting this because you own {ws.name}.
"""
    for to in notices.owner_emails(db, ws.id):
        mail.queue(db, to, f"Shared report links in {ws.name} stopped", body)


# --- opening a link ---------------------------------------------------------------------------------------

@dataclass
class Opened:
    share: ReportShare | None
    report: Report | None
    ws: Workspace | None
    stopped: str | None = None    # why it doesn't open, in words for the visitor


def find(db: Session, raw: str) -> ReportShare | None:
    if not raw or len(raw) > 100:
        return None
    return db.scalar(select(ReportShare).where(ReportShare.token_hash == auth.sha256(raw)))


GONE = "This report is no longer shared. Ask the person who sent you the link for a new one."


def open_link(db: Session, raw: str) -> Opened:
    """The link's report if the link works now. A link that stopped says so, the same way whatever the reason, so
    a visitor learns nothing about the workspace."""
    share = find(db, raw)
    if share is None:
        return Opened(None, None, None, GONE)
    ws = db.get(Workspace, share.workspace_id)
    report = db.get(Report, share.report_id)
    if ws is None or report is None:
        return Opened(share, None, None, GONE)
    if share.revoked_at is None and not plan_allows(db, ws):
        sweep(db, ws)
        db.commit()
    if share.revoked_at is not None or not ws.report_sharing:
        return Opened(share, None, None, GONE)
    if share.expires_at is not None and share.expires_at <= now():
        return Opened(share, None, None, "This link has expired. Ask the person who sent it for a new one.")
    from app import report_review
    if report_review.blocked(db, ws, report):
        return Opened(share, None, None, REVIEWING)
    return Opened(share, report, ws)


def locked(share: ReportShare) -> bool:
    return share.locked_until is not None and share.locked_until > now()


def check_password(db: Session, share: ReportShare, password: str) -> bool:
    """True if ``password`` opens the link. Wrong tries count toward the lock. The caller commits."""
    if share.password_hash is None:
        return True
    db.refresh(share, with_for_update=True)  # parallel guesses queue here, so each one counts toward the lock
    if locked(share):
        return False
    try:
        ok = auth._hasher.verify(share.password_hash, password or "")
    except (VerificationError, InvalidHashError):
        ok = False
    if ok:
        share.failed_tries = 0
        return True
    share.failed_tries = (share.failed_tries or 0) + 1
    if share.failed_tries >= LOCK_AFTER:
        share.failed_tries, share.locked_until = 0, now() + timedelta(minutes=LOCK_MINUTES)
    return False


def cookie_name(share: ReportShare) -> str:
    return f"vaundro_share_{share.id.hex[:12]}"


def cookie_value(share: ReportShare, issued: int | None = None) -> str:
    issued = issued if issued is not None else int(now().timestamp())
    mac = hmac.new(_key(b"cookie"), f"{share.id}|{share.password_hash}|{issued}".encode(), hashlib.sha256)
    return f"{issued}.{mac.hexdigest()[:32]}"


def cookie_ok(share: ReportShare, value: str | None) -> bool:
    if share.password_hash is None:
        return True
    try:
        issued_s, _ = (value or "").split(".", 1)
        issued = int(issued_s)
    except ValueError:
        return False
    if now().timestamp() - issued > COOKIE_HOURS * 3600:
        return False
    return hmac.compare_digest(cookie_value(share, issued), value or "")


def visitor_key(ip: str, agent: str) -> str:
    return hmac.new(_key(b"visitor"), f"{ip}|{agent[:300]}".encode(), hashlib.sha256).hexdigest()[:16]


def record_view(db: Session, share: ReportShare, ip: str, agent: str) -> None:
    """Log one view. The caller commits."""
    db.add(ReportShareView(share_id=share.id, report_id=share.report_id, workspace_id=share.workspace_id,
                           visitor=visitor_key(ip, agent)))
    share.views = (share.views or 0) + 1
    share.last_viewed_at = now()


# --- the sharing page -------------------------------------------------------------------------------------

@dataclass
class LinkRow:
    share: ReportShare
    maker: str | None
    visitors: int

    @property
    def state(self) -> str:
        s = self.share
        if s.revoked_at is not None:
            return REASONS.get(s.revoked_reason or "", "Stopped")
        if s.expires_at is not None and s.expires_at <= now():
            return "Expired"
        return "Working"

    @property
    def working(self) -> bool:
        return self.state == "Working"


def links_for(db: Session, report_id: uuid.UUID) -> list[LinkRow]:
    shares = db.scalars(select(ReportShare).where(ReportShare.report_id == report_id)
                        .order_by(ReportShare.revoked_at.is_not(None), ReportShare.created_at.desc())).all()
    if not shares:
        return []
    makers = {u.id: (u.name or u.email) for u in db.scalars(select(User).where(
        User.id.in_({s.created_by for s in shares if s.created_by})))}
    visitors = dict(db.execute(select(ReportShareView.share_id, func.count(func.distinct(ReportShareView.visitor)))
                               .where(ReportShareView.share_id.in_([s.id for s in shares]))
                               .group_by(ReportShareView.share_id)).all())
    return [LinkRow(s, makers.get(s.created_by), int(visitors.get(s.id, 0))) for s in shares]


def views_for(db: Session, report_id: uuid.UUID, limit: int = 100) -> list[ReportShareView]:
    return list(db.scalars(select(ReportShareView).where(ReportShareView.report_id == report_id)
                           .order_by(ReportShareView.viewed_at.desc(), ReportShareView.id.desc()).limit(limit)))


def get(db: Session, report_id: uuid.UUID, share_id: uuid.UUID) -> ReportShare | None:
    s = db.get(ReportShare, share_id)
    return s if s is not None and s.report_id == report_id else None

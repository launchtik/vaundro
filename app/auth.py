"""Accounts, sessions, API tokens and workspace access.

- Passwords: argon2id (argon2-cffi defaults), rehashed on login when the
  parameters change.
- Browser sessions: a random cookie value; the database keeps only its SHA-256.
- API tokens: ``vd_`` + random; also stored as SHA-256. Sent as
  ``Authorization: Bearer vd_...`` to the JSON API and the MCP server.
- Access: every workspace has members with a role. ``ROLE_RANK`` orders them;
  a route asks for the lowest role it needs. People without access get 404, so
  ids of other workspaces are not confirmed to exist.
- Form posts: checked by Origin/Referer (see ``check_origin``) on top of
  SameSite=Lax cookies.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ApiToken, CustomRole, LoginChallenge, Project, ProjectMember, ProjectRole, User, UserSession, Workspace, WorkspaceInvite, WorkspaceMember

SESSION_COOKIE = "vaundro_session"
TOKEN_PREFIX = "vd_"
ROLES = ("owner", "editor", "viewer")
ROLE_RANK = {"viewer": 0, "editor": 1, "owner": 2}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MIN_PASSWORD = 10
INVITE_DAYS = 14

_hasher = PasswordHasher()
# Verified against when the email is unknown, so a login takes as long either way.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def now() -> datetime:
    return datetime.now(timezone.utc)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def valid_email(email: str) -> bool:
    e = normalize_email(email)
    return 3 <= len(e) <= 254 and "@" in e[1:-1] and " " not in e


# --- passwords ------------------------------------------------------------------------

def password_problem(password: str) -> str | None:
    if len(password or "") < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters for the password."
    if len(password) > 1024:
        return "That password is too long."
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(user: User | None, password: str) -> bool:
    """Check a password in roughly constant time, rehashing old hashes."""
    if user is None or not user.password_hash:
        try:
            _hasher.verify(_DUMMY_HASH, password or "x")
        except VerificationError:
            pass
        return False
    try:
        _hasher.verify(user.password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    return True


def create_user(db: Session, email: str, password: str | None, name: str | None = None) -> User:
    """password None: an account that signs in only with Google, Apple or GitHub (app/social_login.py)."""
    email = normalize_email(email)
    if not valid_email(email):
        raise ValueError("Enter a valid email address.")
    if password is not None and (problem := password_problem(password)):
        raise ValueError(problem)
    if db.scalar(select(User.id).where(User.email == email)):
        raise ValueError("An account with this email already exists. Log in instead.")
    user = User(email=email, name=(name or "").strip()[:200] or None,
                password_hash=hash_password(password) if password is not None else None)
    try:
        with db.begin_nested():  # two sign-ups with one address at once: the unique index decides
            db.add(user)
            db.flush()
    except IntegrityError:
        raise ValueError("An account with this email already exists. Log in instead.")
    return user


def address_in_doubt(user: User) -> bool:
    """Where anyone can sign up, an account whose address was never checked may not be that address's owner: give it
    nothing just because someone named the address (an invite link, which they have to open, is fine)."""
    return get_settings().allow_signup and not user.email_proven


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


# --- login throttling -------------------------------------------------------------------
# In memory, per process: enough to slow password guessing on a single-container
# install. Ten failures in 15 minutes for one email (or one IP) locks that key
# for the rest of the window.

class LoginThrottle:
    def __init__(self, limit: int = 10, window: float = 15 * 60):
        self.limit, self.window = limit, window
        self._fails: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, t: float) -> deque:
        q = self._fails[key]
        while q and t - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, *keys: str) -> bool:
        t = time.monotonic()
        with self._lock:
            return any(len(self._trim(k, t)) >= self.limit for k in keys if k)

    def fail(self, *keys: str) -> None:
        t = time.monotonic()
        with self._lock:
            for k in keys:
                if k:
                    self._trim(k, t).append(t)
            if len(self._fails) > 50_000:  # forget addresses whose tries all ran out, so the dict can't grow forever
                for k in [k for k, q in self._fails.items() if not q or t - q[-1] > self.window]:
                    del self._fails[k]

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


throttle = LoginThrottle()


def wrong_password(request: Request, user: User, password: str, message: str = "Your password is not right.") -> str | None:
    """For pages that ask a signed-in person for their password again: the error to show, or None if it's right.
    Counts with the log-in page's throttle, so a taken-over session can't guess the password here instead.
    An account with no password confirms by signing in with its provider again instead (app/social_login_web.py)."""
    if not user.password_hash:
        from app import social_login_web
        return None if social_login_web.recently_confirmed(request, user) else social_login_web.CONFIRM_FIRST
    keys = (f"e:{user.email}", f"ip:{client_ip(request)}")
    if throttle.blocked(*keys):
        return "Too many wrong passwords. Wait 15 minutes and try again."
    if verify_password(user, password):
        return None
    throttle.fail(*keys)
    return message


def client_ip(request: Request) -> str:
    """The visitor's address: CLIENT_IP_HEADER when set (a proxy that overwrites it, such as
    Railway's X-Real-IP), else the connection's address after FORWARDED_ALLOW_IPS."""
    header = get_settings().client_ip_header.strip()
    if header.lower() == "auto":
        header = "X-Real-IP" if os.environ.get("RAILWAY_ENVIRONMENT_ID") else ""
    elif header.lower() == "none":
        header = ""
    if header:
        value = (request.headers.get(header) or "").split(",")[-1].strip()
        if value:
            return value[:64]
    return request.client.host if request.client else ""


# --- sessions ---------------------------------------------------------------------------

def start_session(db: Session, user: User, user_agent: str | None = None) -> str:
    if user.is_service:  # service accounts use API tokens only (app/service_accounts.py)
        raise ValueError("A service account can't sign in to the web app.")
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=sha256(token), user_id=user.id, user_agent=(user_agent or "")[:300] or None,
                       expires_at=now() + timedelta(days=get_settings().session_days)))
    user.last_login_at = now()
    db.commit()
    return token


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == sha256(token)))
        db.commit()


def end_tokens(db: Session, user_id: uuid.UUID) -> None:
    """Revoke every API token: after a password reset or turning on two-factor sign-in, a token made by whoever
    had the password alone must stop working (it would also get past a workspace's two-factor rule)."""
    db.execute(delete(ApiToken).where(ApiToken.user_id == user_id))


def end_all_sessions(db: Session, user_id: uuid.UUID, keep_token: str | None = None) -> None:
    q = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_token:
        q = q.where(UserSession.token_hash != sha256(keep_token))
    db.execute(q)
    # a half-finished two-factor log-in (right password, code not yet typed) ends too
    db.execute(delete(LoginChallenge).where(LoginChallenge.user_id == user_id))


def _idle_limit() -> timedelta | None:
    minutes = get_settings().session_idle_minutes
    return timedelta(minutes=minutes) if minutes > 0 else None




def live_sessions(db: Session, user_id: uuid.UUID) -> list[UserSession]:
    """The account's sessions that would still be accepted, most recently used first."""
    t = now()
    q = select(UserSession).where(UserSession.user_id == user_id, UserSession.expires_at > t)
    if (idle := _idle_limit()) is not None:
        q = q.where(UserSession.last_seen_at >= t - idle)
    return list(db.scalars(q.order_by(UserSession.last_seen_at.desc(), UserSession.created_at.desc())))


SESSION_HANDLE = 16  # hex characters of the stored hash that name a session on the account page


def session_handle(s: UserSession) -> str:
    """A short name for a session in links and forms. It is part of the hash the database keeps,
    so it can't be turned back into the cookie, and it is only ever used within one account."""
    return s.token_hash[:SESSION_HANDLE]


def end_session_by_handle(db: Session, user_id: uuid.UUID, handle: str) -> bool:
    """Sign out one of this account's sessions. False if the account has no such session."""
    handle = (handle or "").strip().lower()
    if len(handle) != SESSION_HANDLE or any(c not in "0123456789abcdef" for c in handle):
        return False
    found = db.scalars(select(UserSession.token_hash).where(
        UserSession.user_id == user_id, UserSession.token_hash.startswith(handle))).all()
    if len(found) != 1:
        return False
    db.execute(delete(UserSession).where(UserSession.token_hash == found[0]))
    return True


_BROWSERS = (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser/", "Samsung Internet"), ("Firefox/", "Firefox"),
             ("FxiOS/", "Firefox"), ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
_SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("CrOS", "ChromeOS"),
            ("Windows", "Windows"), ("Mac OS X", "macOS"), ("Macintosh", "macOS"), ("Linux", "Linux"))


def device_label(user_agent: str | None) -> str:
    """'Chrome on macOS' from a User-Agent header; good enough to recognise your own devices."""
    ua = user_agent or ""
    browser = next((name for mark, name in _BROWSERS if mark in ua), None)
    system = next((name for mark, name in _SYSTEMS if mark in ua), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser or system:
        return browser or system
    return "Unknown device" if not ua else ua[:60]


def user_for_session(db: Session, token: str) -> User | None:
    """The user behind a session cookie, or None if it is unknown, past its lifetime or idle too long.

    Sessions end SESSION_DAYS after sign-in at the latest (``expires_at`` does not slide), and
    after SESSION_IDLE_MINUTES without a request. ``last_seen_at`` is refreshed at most every few
    minutes, so idle sign-out can happen up to a quarter of the idle limit late.
    """
    s = db.get(UserSession, sha256(token))
    if s is None:
        return None
    t = now()
    idle = _idle_limit()
    if s.expires_at <= t or (idle is not None and t - s.last_seen_at > idle):
        db.delete(s)
        db.commit()
        return None
    touch = min(timedelta(minutes=10), idle / 4) if idle is not None else timedelta(minutes=10)
    if t - s.last_seen_at > touch:  # without a write on every request
        s.last_seen_at = t
        db.commit()
    user = db.get(User, s.user_id)
    return None if user is None or user.is_service else user


def _cookie_secure(request: Request) -> bool:
    secure = get_settings().cookie_secure
    if secure is None:  # https directly, or behind a proxy whose public address is https
        secure = request.url.scheme == "https" or (get_settings().base_url or "").startswith("https://")
    return secure


ONCE_COOKIE = "vaundro_once"


def set_once_cookie(response, request: Request, path: str, value: str) -> None:
    """Carries a just-made secret (new API token, invite link) across the redirect after the form
    post, so refreshing the page can't make another one. Read once, then cleared; lives 2 minutes."""
    response.set_cookie(ONCE_COOKIE, value, max_age=120, httponly=True, samesite="strict",
                        secure=_cookie_secure(request), path=path)


def take_once_cookie(request: Request, response, path: str) -> str | None:
    value = request.cookies.get(ONCE_COOKIE)
    if value:
        response.delete_cookie(ONCE_COOKIE, path=path)
    return value


def set_session_cookie(response, request: Request, token: str) -> None:
    secure = _cookie_secure(request)
    response.set_cookie(SESSION_COOKIE, token, max_age=get_settings().session_days * 86400, httponly=True,
                        samesite="lax", secure=secure, path="/")


def clear_session_cookie(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


# --- API tokens -----------------------------------------------------------------------------

def create_token(db: Session, user: User, name: str, scope: str = "read") -> tuple[ApiToken, str]:
    if scope not in ("read", "write"):
        raise ValueError("scope must be read or write")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    tok = ApiToken(user_id=user.id, name=(name or "").strip()[:100] or "API token", token_hash=sha256(raw),
                   prefix=raw[:10], scope=scope)
    db.add(tok)
    db.commit()
    return tok, raw


def lookup_token(db: Session, raw: str) -> tuple[User, ApiToken] | None:
    if not raw or not raw.startswith(TOKEN_PREFIX):
        return None
    tok = db.scalar(select(ApiToken).where(ApiToken.token_hash == sha256(raw)))
    if tok is None:
        return None
    user = db.get(User, tok.user_id)
    if user is None:
        return None
    if tok.last_used_at is None or now() - tok.last_used_at > timedelta(minutes=10):
        tok.last_used_at = now()
        db.commit()
    return user, tok


def bearer(request: Request) -> str | None:
    h = request.headers.get("authorization") or ""
    scheme, _, value = h.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


# --- who is asking ---------------------------------------------------------------------------

def resolve(request: Request, db: Session) -> User | None:
    """The signed-in user for this request (Bearer token first, then session cookie)."""
    if hasattr(request.state, "user"):
        return request.state.user
    user, scope = None, None
    if (raw := bearer(request)) is not None:
        found = lookup_token(db, raw)
        if found is None:
            raise HTTPException(401, "invalid API token", headers={"WWW-Authenticate": "Bearer"})
        user, tok = found
        scope = tok.scope
        from app.billing import ratelimit  # hosted plans only; imported here to avoid an import cycle
        if (over := ratelimit.hit(db, tok.id, user)) is not None:
            raise HTTPException(429, over.message, headers={"Retry-After": str(over.retry_after)})
    elif cookie := request.cookies.get(SESSION_COOKIE):
        user = user_for_session(db, cookie)
        scope = "write" if user else None
        request.state.session_ended = user is None  # expired or idle: say so on the login page
    request.state.user = user
    request.state.token_scope = scope
    return user


def must_confirm_email(user: User) -> bool:
    """An account from open sign-up that hasn't used its confirmation link, while the check is on."""
    if user.email_confirmed_at is not None:
        return False
    from app import mail  # imported here: app.mail is optional plumbing, not part of who-is-asking
    return mail.check_signups()


# --- workspace access ---------------------------------------------------------------------------

# A workspace whose owners require two-factor sign-in (app/workspace_rules.py) is closed to a member who hasn't
# turned it on: role_in, workspace_ids_for and workspaces_for leave it out, so every page, API and MCP request
# treats it as if they weren't a member. They stay a member, and it opens again once they turn it on.
# member_role and all_workspaces_for ignore that rule; use them only for membership itself (joining, leaving,
# deleting an account), never to decide what someone may see.

class TwoFactorRequired(HTTPException):
    """A member opened a workspace that requires two-factor sign-in, which their account doesn't have on."""

    def __init__(self, ws: Workspace):
        super().__init__(403, f"{ws.name} requires two-factor sign-in. Turn it on under Account to open it.")
        self.ws = ws


def _two_factor_on(user: User) -> bool:
    # A service account never signs in, so a rule about how people sign in doesn't close the workspace to it.
    return user.totp_enabled_at is not None or user.is_service


def member_role(db: Session, user: User | None, workspace_id: uuid.UUID) -> str | None:
    """The user's role in the workspace, whatever its sign-in rules. Not for deciding access: see role_in."""
    if user is None:
        return None
    return db.scalar(select(WorkspaceMember.role).where(WorkspaceMember.workspace_id == workspace_id,
                                                       WorkspaceMember.user_id == user.id))


def role_in(db: Session, user: User | None, workspace_id: uuid.UUID) -> str | None:
    """The user's role, or None if they aren't a member or the workspace is closed to them (see above)."""
    if user is None:
        return None
    row = db.execute(select(WorkspaceMember.role, Workspace.require_two_factor)
                     .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
                     .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id)).first()
    if row is None or (row.require_two_factor and not _two_factor_on(user)):
        return None
    return row.role


def closed_by_two_factor(db: Session, user: User | None, workspace_id: uuid.UUID) -> Workspace | None:
    """The workspace, if the user is a member and it is closed to them only because it requires two-factor sign-in."""
    if user is None or _two_factor_on(user) or member_role(db, user, workspace_id) is None:
        return None
    ws = db.get(Workspace, workspace_id)
    return ws if ws is not None and ws.require_two_factor else None


def has_role(role: str | None, need: str) -> bool:
    return role is not None and ROLE_RANK[role] >= ROLE_RANK[need]


def check_role(db: Session, user: User, workspace_id: uuid.UUID, need: str, not_found: str = "workspace not found") -> str:
    role = role_in(db, user, workspace_id)
    if role is None:
        if (closed := closed_by_two_factor(db, user, workspace_id)) is not None:
            raise TwoFactorRequired(closed)
        raise HTTPException(404, not_found)
    if not has_role(role, need):
        raise HTTPException(403, f"this needs the {need} role in the workspace (you are {role})")
    return role


def workspace_ids_for(db: Session, user: User) -> list[uuid.UUID]:
    """The workspaces this user may open (see role_in)."""
    q = (select(WorkspaceMember.workspace_id).join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
         .where(WorkspaceMember.user_id == user.id))
    if not _two_factor_on(user):
        q = q.where(Workspace.require_two_factor.is_(False))
    return list(db.scalars(q))


def all_workspaces_for(db: Session, user: User) -> list[tuple[Workspace, str]]:
    """Every workspace the user is a member of, with their role, including ones closed to them (see role_in)."""
    return list(db.execute(select(Workspace, WorkspaceMember.role).join(WorkspaceMember)
                           .where(WorkspaceMember.user_id == user.id).order_by(Workspace.created_at)).all())


def workspaces_for(db: Session, user: User) -> list[tuple[Workspace, str]]:
    """The workspaces this user may open, with their role (see role_in)."""
    rows = all_workspaces_for(db, user)
    return rows if _two_factor_on(user) else [(ws, role) for ws, role in rows if not ws.require_two_factor]


def closed_workspaces_for(db: Session, user: User) -> list[Workspace]:
    """Workspaces the user is a member of but can't open until they turn on two-factor sign-in."""
    if _two_factor_on(user):
        return []
    return [ws for ws, _ in all_workspaces_for(db, user) if ws.require_two_factor]


def add_member(db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID, role: str) -> WorkspaceMember:
    if role not in ROLES:
        raise ValueError("role must be owner, editor or viewer")
    if (u := db.get(User, user_id)) is not None and u.is_service:
        if u.service_workspace_id != workspace_id:
            raise ValueError("A service account belongs to one workspace and can't join another.")
        if role == "owner":
            raise ValueError("A service account can be an editor or a viewer, not an owner.")
    m = db.get(WorkspaceMember, (workspace_id, user_id))
    if m is None:
        m = WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role)
        db.add(m)
    elif ROLE_RANK[role] > ROLE_RANK[m.role]:  # joining again never lowers a role
        m.role = role
        m.paused_role = None  # paused after a plan change (app/billing) and given a role again
    db.flush()
    return m


def lock_workspace(db: Session, workspace_id: uuid.UUID) -> None:
    """Row lock so concurrent role changes in one workspace run one after another (Postgres)."""
    db.execute(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update())


def owner_count(db: Session, workspace_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner")) or 0


def adopt_orphan_workspaces(db: Session, user: User) -> int:
    """Make ``user`` owner of workspaces that have no members (made before accounts existed)."""
    orphans = db.scalars(select(Workspace.id).where(~select(WorkspaceMember.user_id).where(
        WorkspaceMember.workspace_id == Workspace.id).exists())).all()
    for ws_id in orphans:
        add_member(db, ws_id, user.id, "owner")
    return len(orphans)


def project_workspace_role(db: Session, user: User, project_id: uuid.UUID, need: str,
                           area: str | None = None) -> tuple[Project, str]:
    """The project and the user's role on it (project_role), if they may see it (404 if not, as if it didn't
    exist). ``area`` is what the request changes (area_for), for custom roles."""
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "project not found")
    role = role_in(db, user, p.workspace_id)
    if role is None or not can_see_project(db, user, p, role):
        if role is None and (closed := closed_by_two_factor(db, user, p.workspace_id)) is not None \
                and can_see_project(db, user, p, member_role(db, user, p.workspace_id)):
            raise TwoFactorRequired(closed)
        raise HTTPException(404, "project not found")
    role = project_role(db, user, p, role, area)
    if not has_role(role, need):
        raise HTTPException(403, f"this needs the {need} role on this project (you are {role})")
    return p, role


# --- project roles and custom roles (master plan step 74, migration 0060) ------------------------------------
# An owner can give a member another role (viewer or editor) on one project, and on Business make named roles
# from PERMISSIONS. A custom role is held by a viewer: everywhere it isn't asked about they are a viewer, and on a
# project request whose area (area_for) the role lists they are an editor. Plans: "project_permissions" (Team+)
# and "custom_roles" (Business). Without the feature a project role that lowers someone still applies and one
# that raises them doesn't, and custom roles give nothing, so a smaller plan never opens anything up.

PERMISSIONS = {
    "interviews": "Add, edit and delete interviews (uploads, imports, recordings, corrections, redaction)",
    "highlights": "Make, edit, tag and delete highlights, project tags and suggested tags",
    "reports": "Write, publish and share reports",
    "decisions": "Write and change decision notes",
    "ai": "Run AI analysis (themes, summaries, questions)",
}
# First path part after /p/{id}/ or /api/v1/projects/{id}/ -> permission. Anything not here needs a real editor
# (project name, privacy, people, sharing settings).
_AREAS = {"transcripts": "interviews", "import": "interviews", "imports": "interviews",
          "recordings": "interviews", "drive": "interviews",
          "t": "highlights", "h": "highlights", "highlights": "highlights", "tags": "highlights",
          "tag-suggestions": "highlights", "suggestions": "highlights",
          "r": "reports", "reports": "reports", "report-templates": "reports",
          "d": "decisions", "decisions": "decisions", "ai": "ai"}
_PROJECT_PATH = re.compile(r"^(?:/api/v1/projects|/p)/[^/]+(?:/(.*))?$")


def area_for(path: str, method: str = "GET") -> str | None:
    """Which PERMISSIONS key a project request is about, or None (only full editors)."""
    m = _PROJECT_PATH.match(path)
    if m is None:
        return None
    parts = (m.group(1) or "").rstrip("/").split("/")
    if parts[0] == "":  # the project itself: its page shows the upload form; renaming or deleting it is a setting
        return "interviews" if method in SAFE_METHODS else None
    if parts[-1] == "collect":  # adding to a collection, which is the workspace's
        return None
    if parts[0] in ("t", "transcripts") and len(parts) > 2:  # one interview: /t/{id}/<what>
        return {"ai": "ai", "highlights": "highlights", "tag-suggestions": "highlights"}.get(parts[2], "interviews")
    return _AREAS.get(parts[0])


def _plan_allows(db: Session, workspace_id: uuid.UUID, feature: str) -> bool:
    from app import billing  # imported here to avoid an import cycle
    return billing.allows(db, db.get(Workspace, workspace_id), feature)


def custom_role_of(db: Session, user: User, workspace_id: uuid.UUID) -> CustomRole | None:
    return db.scalar(select(CustomRole).join(WorkspaceMember, WorkspaceMember.custom_role_id == CustomRole.id)
                     .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id,
                            WorkspaceMember.role == "viewer"))


def workspace_editor(db: Session, user: User, workspace_id: uuid.UUID) -> bool:
    """For project routes that also change something of the whole workspace's (shared tags, report templates for every
    project, collections): an editor of one project, or a custom role, isn't enough for that part."""
    return has_role(role_in(db, user, workspace_id), "editor")


def read_only_project_ids(db: Session, user: User, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    """Projects a workspace editor was made a viewer on, for workspace pages that change highlights across projects."""
    if role_in(db, user, workspace_id) == "owner":
        return []
    return list(db.scalars(select(ProjectRole.project_id).join(Project, Project.id == ProjectRole.project_id).where(
        Project.workspace_id == workspace_id, ProjectRole.user_id == user.id, ProjectRole.role == "viewer")))


def project_role(db: Session, user: User, p: Project, role: str | None, area: str | None = None) -> str | None:
    """The user's role on ``p`` given their workspace ``role`` (see the comment above PERMISSIONS)."""
    if role is None or role == "owner":
        return role
    pr = db.get(ProjectRole, (p.id, user.id))
    if pr is not None and (ROLE_RANK[pr.role] <= ROLE_RANK[role]
                           or _plan_allows(db, p.workspace_id, "project_permissions")):
        return pr.role
    if role == "viewer" and area is not None and (cr := custom_role_of(db, user, p.workspace_id)) is not None \
            and area in cr.permissions and _plan_allows(db, p.workspace_id, "custom_roles"):
        return "editor"
    return role


def tag_role(db: Session, user: User, project_id: uuid.UUID | None, role: str | None) -> str | None:
    """A workspace editor's role on a tag, for the workspace-wide tag routes: a project's own tags (``project_id``)
    follow a lowered role on that project. Never more than ``role``: those routes need a workspace editor."""
    if project_id is None or not has_role(role, "editor"):
        return role
    return project_role(db, user, db.get(Project, project_id), role)


def need_tag_role(role: str | None, need: str) -> None:
    if not has_role(role, need):
        raise HTTPException(403, f"this needs the {need} role on this tag's project (you are {role})")


# --- private projects ---------------------------------------------------------------------------
# A private project is seen only by the workspace's owners and the people listed in project_members, who must
# also still be members of the workspace. Everything that lists or searches projects, transcripts, highlights
# or tags across a workspace leaves out hidden_project_ids(). Making a project private, and adding people to
# one, is the hosted plans' "private_projects" feature (app/billing); a project stays private, and hidden,
# whatever the plan, so a lapsed plan never shows anyone what they could not see before.

def is_project_member(db: Session, user: User, project_id: uuid.UUID) -> bool:
    return db.get(ProjectMember, (project_id, user.id)) is not None


def can_see_project(db: Session, user: User, p: Project, role: str | None) -> bool:
    if role is None:
        return False
    return not p.private or role == "owner" or is_project_member(db, user, p.id)


def forget_project_access(db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Take someone off every private project, and every role on one project, in a workspace they are leaving,
    so rejoining later doesn't quietly give them those back."""
    in_ws = select(Project.id).where(Project.workspace_id == workspace_id)
    db.execute(delete(ProjectMember).where(ProjectMember.user_id == user_id, ProjectMember.project_id.in_(in_ws)))
    db.execute(delete(ProjectRole).where(ProjectRole.user_id == user_id, ProjectRole.project_id.in_(in_ws)))


def hidden_project_ids(db: Session, user: User, workspace_ids) -> list[uuid.UUID]:
    """Private projects in these workspaces that ``user`` may not see. Usually empty."""
    ids = list(workspace_ids)
    if not ids:
        return []
    owner = select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == Project.workspace_id,
                                                 WorkspaceMember.user_id == user.id, WorkspaceMember.role == "owner")
    member = select(ProjectMember.user_id).where(ProjectMember.project_id == Project.id,
                                                ProjectMember.user_id == user.id)
    return list(db.scalars(select(Project.id).where(Project.workspace_id.in_(ids), Project.private.is_(True),
                                                    ~owner.exists(), ~member.exists())))


# --- invites ------------------------------------------------------------------------------------

def create_invite(db: Session, workspace_id: uuid.UUID, role: str, created_by: User, email: str | None = None
                  ) -> tuple[WorkspaceInvite, str]:
    if role not in ROLES:
        raise ValueError("role must be owner, editor or viewer")
    email = normalize_email(email or "") or None
    if email and not valid_email(email):
        raise ValueError("That email address does not look right.")
    from app import workspace_rules  # imported here to avoid an import cycle
    if email and (problem := workspace_rules.join_problem(db.get(Workspace, workspace_id), email)):
        raise ValueError(problem)
    raw = secrets.token_urlsafe(24)
    inv = WorkspaceInvite(workspace_id=workspace_id, email=email, role=role, token_hash=sha256(raw),
                          created_by=created_by.id, expires_at=now() + timedelta(days=INVITE_DAYS))
    db.add(inv)
    db.commit()
    return inv, raw


def find_invite(db: Session, raw: str) -> WorkspaceInvite | None:
    inv = db.scalar(select(WorkspaceInvite).where(WorkspaceInvite.token_hash == sha256(raw or "")))
    if inv is None or inv.accepted_at is not None or inv.expires_at <= now():
        return None
    return inv


class AlreadyMember(ValueError):
    """The invite was not used: this account is already in the workspace."""


def accept_invite(db: Session, inv: WorkspaceInvite, user: User) -> None:
    if inv.email and inv.email != user.email:
        raise ValueError(f"This invite is for {inv.email}. Log in with that address to accept it.")
    if member_role(db, user, inv.workspace_id) is not None:  # members change roles on the Members page, not with a link
        raise AlreadyMember()
    from app import workspace_rules  # an owner may limit which email domains can join
    if problem := workspace_rules.join_problem(db.get(Workspace, inv.workspace_id), user.email):
        raise ValueError(problem)
    from app import billing  # hosted plans: the member limit (does nothing on self-hosted installs)
    if billing.member_limit_problem(
            db, db.get(Workspace, inv.workspace_id), role=inv.role):
        raise ValueError("This workspace can't take another editor on its current plan, so the invite can't be "
                         "used right now. Ask the workspace owner.")
    # claim it in one statement: of two people using the link at once, the second waits here and then finds it used
    if not db.execute(update(WorkspaceInvite).where(WorkspaceInvite.id == inv.id, WorkspaceInvite.accepted_at.is_(None))
                      .values(accepted_at=now(), accepted_by=user.id)).rowcount:
        raise ValueError("This invite link was already used.")
    add_member(db, inv.workspace_id, user.id, inv.role)
    db.commit()


def base_url(request: Request) -> str:
    configured = get_settings().base_url
    return configured.rstrip("/") if configured else str(request.base_url).rstrip("/")


# --- cross-site request check ------------------------------------------------------------------------

def check_origin(request: Request) -> bool:
    """For state-changing requests from a browser: the Origin (or Referer) must be this site.

    Requests that carry a Bearer token are not sent automatically by browsers, so
    they skip the check. Everything else that is not GET/HEAD/OPTIONS needs a
    matching Origin or Referer; modern browsers send Origin on every form post.
    """
    if request.method in SAFE_METHODS:
        return True
    if request.url.path == "/mcp":  # the MCP server takes only Bearer tokens, never the session cookie
        return True
    if bearer(request) and request.url.path.startswith("/api/"):  # web routes never accept tokens
        return True
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return False
    got = urlsplit(source).netloc.lower()
    allowed = {request.headers.get("host", "").lower()}
    if b := get_settings().base_url:
        allowed.add(urlsplit(b).netloc.lower())
    return got in allowed

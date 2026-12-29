"""Web pages for accounts: first-run setup, log in/out, sign up, invites, account
settings (password, API tokens) and workspace members."""
import secrets
import uuid

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app import (access_log, account_web, audit, auth, billing, deletion, demo_mode, email_links, export, invite_mail,
                 log_tools, mail, org, terms, two_factor, usage, workspace_import, workspace_rules)
from app import roles_web, service_accounts
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import (ApiToken, CustomRole, User, UserIdentity, Workspace, WorkspaceInvite,
                        WorkspaceMember)
from app.web import WebUser, _redirect, _render, _ws

router = APIRouter(include_in_schema=False)


def _safe_next(value: str | None, fallback: str = "/") -> str:
    v = (value or "").strip()
    return v if v.startswith("/") and not v.startswith("//") and "\\" not in v else fallback


def _signed_in(request: Request, db: Session) -> User | None:
    try:
        return auth.resolve(request, db)
    except HTTPException:
        return None


def _login_response(request: Request, db: Session, user: User, to: str):
    token = auth.start_session(db, user, request.headers.get("user-agent"))
    resp = _redirect(to)
    auth.set_session_cookie(resp, request, token)
    return resp


# --- first run ---------------------------------------------------------------------------

@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, db: Session = SessionDep):
    if auth.user_count(db):
        return _redirect("/login")
    return _render(request, "setup.html", needs_token=get_settings().setup_token is not None, user=None)


@router.post("/setup", response_class=HTMLResponse)
def setup(request: Request, email: str = Form(""), name: str = Form(""), password: str = Form(""),
          setup_token: str = Form(""), db: Session = SessionDep):
    expected = get_settings().setup_token
    db.execute(text("SELECT pg_advisory_xact_lock(4242001)"))  # two people racing for the first account
    if auth.user_count(db):
        return _redirect("/login", "This instance is already set up. Log in.")

    def again(error: str):
        db.rollback()
        return _render(request, "setup.html", status_code=400, error=error, email=email, name=name,
                       needs_token=expected is not None, user=None)

    ip = f"ip:{auth.client_ip(request)}"
    if setup_throttle.blocked(ip):
        return again("Too many wrong setup tokens. Wait 15 minutes and try again.")
    if expected is not None and not secrets.compare_digest(setup_token.strip(), expected.get_secret_value()):
        setup_throttle.fail(ip)
        return again("The setup token does not match SETUP_TOKEN on the server.")
    try:
        user = auth.create_user(db, email, password, name)
    except ValueError as e:
        return again(str(e))
    adopted = auth.adopt_orphan_workspaces(db, user)
    audit.record(db, "account.created", request=request, actor=user, target=user.email, first_account=True)
    db.commit()
    return _login_response(request, db, user, "/" if adopted else "/?welcome=1")


# --- log in / out ----------------------------------------------------------------------------

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", db: Session = SessionDep):
    if demo_mode.enabled():  # the log-in page is the demo's start page
        if _signed_in(request, db):
            return _redirect(_safe_next(next))
        return _render(request, "login.html", user=None)
    if not auth.user_count(db):
        return _redirect("/setup")
    if _signed_in(request, db):
        return _redirect(_safe_next(next))
    providers = _providers()
    return _render(request, "login.html", next=_safe_next(next, ""), user=None, providers=providers,
                   with_email=not providers or request.query_params.get("with") == "email",
                   allow_signup=get_settings().allow_signup, mail_on=mail.enabled())


def _providers() -> list[dict]:
    from app import social_login_web  # imports this module
    return social_login_web.buttons()


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, email: str = Form(""), password: str = Form(""), next: str = Form(""),
          db: Session = SessionDep):
    email_n, ip = auth.normalize_email(email), auth.client_ip(request)
    keys = (f"e:{email_n}", f"ip:{ip}")
    ctx = dict(next=_safe_next(next, ""), email=email, user=None, allow_signup=get_settings().allow_signup,
               mail_on=mail.enabled(), providers=_providers(), with_email=True)
    user = db.scalar(select(User).where(User.email == email_n))
    if auth.throttle.blocked(*keys):
        audit.record(db, "login.blocked", ip=ip, actor=user, actor_email=email_n or None, target=email_n or None)
        db.commit()
        return _render(request, "login.html", status_code=429, error="Too many failed attempts. Wait 15 minutes and try again.", **ctx)
    if not auth.verify_password(user, password):
        auth.throttle.fail(*keys)
        audit.record(db, "login.failed", ip=ip, actor=user, actor_email=email_n or None, target=email_n or None,
                     reason="wrong password" if user else "no such account")
        db.commit()
        return _render(request, "login.html", status_code=400, error="That email and password don't match.", **ctx)
    auth.throttle.reset(f"e:{email_n}")
    if two_factor.is_on(user):  # the password was right; now the code from the authenticator app
        raw = two_factor.start_challenge(db, user, _safe_next(next), request.headers.get("user-agent"))
        db.commit()
        resp = _redirect("/login/code")
        two_factor.set_challenge_cookie(resp, request, raw)
        return resp
    audit.record(db, "login.success", ip=ip, actor=user, target=user.email,
                 device=auth.device_label(request.headers.get("user-agent")))
    db.commit()
    return _login_response(request, db, user, _safe_next(next))


CODE_EXPIRED = "That log-in took too long or had too many wrong codes. Log in again."


@router.get("/login/code", response_class=HTMLResponse)
def login_code_page(request: Request, db: Session = SessionDep):
    found = two_factor.find_challenge(db, request.cookies.get(two_factor.CHALLENGE_COOKIE))
    if found is None:
        resp = _redirect("/login", CODE_EXPIRED if request.cookies.get(two_factor.CHALLENGE_COOKIE) else None)
        two_factor.clear_challenge_cookie(resp)
        return resp
    return _render(request, "login_code.html", user=None)


@router.post("/login/code", response_class=HTMLResponse)
def login_code(request: Request, code: str = Form(""), db: Session = SessionDep):
    found = two_factor.find_challenge(db, request.cookies.get(two_factor.CHALLENGE_COOKIE))
    if found is None:
        resp = _redirect("/login", CODE_EXPIRED)
        two_factor.clear_challenge_cookie(resp)
        return resp
    ch, user = found
    ip, key = auth.client_ip(request), f"u:{user.id}"
    if two_factor.code_throttle.blocked(key):
        audit.record(db, "login.blocked", ip=ip, actor=user, target=user.email, reason="too many wrong codes")
        db.commit()
        return _render(request, "login_code.html", status_code=429, user=None,
                       error="Too many wrong codes. Wait 15 minutes and try again.")
    how = two_factor.check(db, user, code)
    if how is None:
        two_factor.code_throttle.fail(key)
        ch.attempts += 1
        audit.record(db, "login.failed", ip=ip, actor=user, target=user.email, reason="wrong two-factor code")
        db.commit()
        if ch.attempts >= two_factor.CHALLENGE_ATTEMPTS:
            resp = _redirect("/login", CODE_EXPIRED)
            two_factor.clear_challenge_cookie(resp)
            return resp
        return _render(request, "login_code.html", status_code=400, user=None,
                       error="That code isn't right. Try the code that shows now in your authenticator app.")
    two_factor.code_throttle.reset(key)
    to = _safe_next(ch.next)
    db.delete(ch)
    audit.record(db, "login.success", ip=ip, actor=user, target=user.email,
                 device=auth.device_label(ch.user_agent),
                 second_step="recovery code" if how == "recovery" else "authenticator app")
    if how == "recovery":
        left = two_factor.recovery_left(db, user)
        audit.record(db, "account.recovery_code_used", ip=ip, actor=user, target=user.email, left=left)
        _security_mail(db, user, "A recovery code was used to log in",
                       f"A recovery code was used to log in to your account just now. You have {left} left.")
    msg = None
    if how == "recovery":
        msg = f"You used a recovery code. {left} left." + (" Make new ones on your account page." if left <= 3 else "")
    db.commit()
    token = auth.start_session(db, user, request.headers.get("user-agent"))
    resp = _redirect(to, msg)
    auth.set_session_cookie(resp, request, token)
    two_factor.clear_challenge_cookie(resp)
    return resp


def _security_mail(db: Session, user: User, subject: str, what: str) -> None:
    """Tell the account's owner about a change to how they sign in (when email is set up)."""
    if not mail.enabled():
        return
    name = get_settings().app_name
    mail.queue(db, user.email, f"{subject} ({name})", f"""Hi {user.name or ''},

{what}

If this wasn't you, change your password now and check the devices on your account page:
{mail.link("/account#sessions")}
""".replace("Hi ,", "Hi,"))


@router.post("/logout")
def logout(request: Request, db: Session = SessionDep):
    if (who := _signed_in(request, db)) is not None:
        audit.record(db, "logout", request=request, actor=who, target=who.email)
        db.commit()
    auth.end_session(db, request.cookies.get(auth.SESSION_COOKIE))
    resp = _redirect("/login", "You left the demo. Your copy is deleted within a day." if demo_mode.enabled()
                     else "You are logged out.")
    auth.clear_session_cookie(resp)
    return resp


# --- password reset and the sign-up address check (only with email set up: app/mail.py) --------------

# New accounts from one address (open sign-up and invites), and guesses at SETUP_TOKEN.
signup_throttle = auth.LoginThrottle(limit=20, window=60 * 60)
setup_throttle = auth.LoginThrottle(limit=10, window=15 * 60)

# Separate from the log-in throttle: asking for reset links must not lock anyone out of logging in.
# 5 emails per address (or account) and 30 requests per IP address in 15 minutes.
link_throttle = auth.LoginThrottle(limit=5, window=15 * 60)
link_ip_throttle = auth.LoginThrottle(limit=30, window=15 * 60)

RESET_SENT = ("If an account uses that address, we've sent it a link to choose a new password. "
              "The link works for an hour. Check your spam folder if it doesn't arrive.")


def _reset_mail(db: Session, user: User) -> None:
    raw = email_links.create(db, user, "reset")
    name = get_settings().app_name
    mail.queue(db, user.email, f"Reset your {name} password", f"""Hi {user.name or ''},

Someone, hopefully you, asked to reset the password for your {name} account ({user.email}).

Choose a new password here. The link works once, for one hour:
{mail.link(f"/reset/{raw}")}

If you didn't ask for this, you can ignore this email. Your password stays the same.
""".replace("Hi ,", "Hi,"))


def _confirm_mail(db: Session, user: User) -> None:
    raw = email_links.create(db, user, "confirm")
    name = get_settings().app_name
    mail.queue(db, user.email, f"Confirm your email for {name}", f"""Hi {user.name or ''},

Thanks for signing up for {name}. Confirm that {user.email} is your address:
{mail.link(f"/confirm/{raw}")}

The link works for 3 days. If you didn't sign up, you can ignore this email and the account won't be used.
""".replace("Hi ,", "Hi,"))


@router.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request, db: Session = SessionDep):
    if not mail.enabled():
        return _redirect("/login")
    return _render(request, "forgot.html", user=None)


@router.post("/forgot", response_class=HTMLResponse)
def forgot(request: Request, email: str = Form(""), db: Session = SessionDep):
    """Always the same answer, so the page can't be used to find out who has an account."""
    if not mail.enabled():
        return _redirect("/login")
    email_n, ip = auth.normalize_email(email), auth.client_ip(request)
    if not auth.valid_email(email_n):
        return _render(request, "forgot.html", status_code=400, error="Enter a valid email address.",
                       email=email, user=None)
    if link_throttle.blocked(f"e:{email_n}") or link_ip_throttle.blocked(f"ip:{ip}"):
        return _render(request, "forgot.html", status_code=429, email=email, user=None,
                       error="Too many reset requests. Wait 15 minutes and try again.")
    link_throttle.fail(f"e:{email_n}")
    link_ip_throttle.fail(f"ip:{ip}")
    user = db.scalar(select(User).where(User.email == email_n))
    # an account that logs in only with Google, Apple or GitHub can set a password this way too
    if user is not None and not user.is_service and not demo_mode.is_demo_user(user):
        _reset_mail(db, user)
        audit.record(db, "account.password_reset_requested", ip=ip, actor=user, target=user.email)
    db.commit()
    return _render(request, "forgot.html", sent=RESET_SENT, user=None)


@router.get("/reset/{token}", response_class=HTMLResponse)
def reset_page(token: str, request: Request, db: Session = SessionDep):
    found = email_links.find(db, token, "reset")
    return _render(request, "reset.html", status_code=200 if found else 404, valid=bool(found),
                   token=token if found else "", account=found[1].email if found else None, user=None)


@router.post("/reset/{token}", response_class=HTMLResponse)
def reset(token: str, request: Request, password: str = Form(""), db: Session = SessionDep):
    found = email_links.find(db, token, "reset")
    if found is None:
        return _render(request, "reset.html", status_code=404, valid=False, user=None)
    link, user = found
    if problem := auth.password_problem(password):
        return _render(request, "reset.html", status_code=400, valid=True, token=token, account=user.email,
                       error=problem, user=None)
    email_links.use(db, link)
    if not user.email_proven:  # whoever made the account may have linked their own provider: that ends here too
        db.execute(delete(UserIdentity).where(UserIdentity.user_id == user.id))
        user.email_confirmed_at = auth.now()  # the link reached this address
    user.password_hash = auth.hash_password(password)
    auth.end_all_sessions(db, user.id)
    auth.end_tokens(db, user.id)
    auth.throttle.reset(f"e:{user.email}")
    audit.record(db, "account.password_reset_by_email", request=request, actor=user, target=user.email)
    db.commit()
    return _redirect("/login", "Your password is changed, every device was logged out and your API tokens were "
                     "revoked. Log in with the new one.")


@router.get("/confirm-email", response_class=HTMLResponse)
def confirm_email_page(request: Request, db: Session = SessionDep):
    user = _signed_in(request, db)
    if user is None:
        return _redirect("/login")
    if user.email_confirmed_at is not None or not mail.check_signups():
        return _redirect("/")
    return _render(request, "confirm_email.html", account=user.email, user=None)


@router.post("/confirm-email/send", response_class=HTMLResponse)
def confirm_email_send(request: Request, db: Session = SessionDep):
    user = _signed_in(request, db)
    if user is None:
        return _redirect("/login")
    if user.email_confirmed_at is not None or not mail.check_signups():
        return _redirect("/")
    if link_throttle.blocked(f"c:{user.id}"):
        return _redirect("/confirm-email", "You've asked for several emails already. Wait 15 minutes and try again.")
    link_throttle.fail(f"c:{user.id}")
    _confirm_mail(db, user)
    db.commit()
    return _redirect("/confirm-email", f"We sent a new link to {user.email}.")


@router.get("/confirm/{token}")
def confirm_email(token: str, request: Request, db: Session = SessionDep):
    found = email_links.find(db, token, "confirm")
    if found is None:
        signed_in = _signed_in(request, db)
        if signed_in is not None and signed_in.email_confirmed_at is not None:
            return _redirect("/", "Your email address is already confirmed.")
        return _redirect("/confirm-email" if signed_in else "/login",
                         "This link has expired or was already used." + (" Send a new one below." if signed_in else ""))
    link, user = found
    # The link proves who reads the mailbox, not who chose the password: without this, someone's sign-up with another
    # person's address starts working when that person (or a mail scanner) opens the link.
    signed_in = _signed_in(request, db)
    if signed_in is None:
        return _redirect(f"/login?with=email&next=/confirm/{token}", "Log in with the password you signed up with to "
                         "confirm your email address. If you didn't sign up, you can close this page.")
    if signed_in.id != user.id:
        return _redirect("/", f"That link is for {user.email}. Log in to that account and open it again.")
    email_links.use(db, link)
    if user.email_confirmed_at is None:
        user.email_confirmed_at = auth.now()
        audit.record(db, "account.email_confirmed", request=request, actor=user, target=user.email)
    db.commit()
    return _redirect("/", "Thanks, your email address is confirmed.")


# --- public demo (DEMO_MODE=true only) --------------------------------------------------------

@router.post("/demo/start", response_class=HTMLResponse)
def demo_start(request: Request, db: Session = SessionDep):
    """A throwaway account with its own copy of the sample workspace, signed in straight away."""
    if not demo_mode.enabled():
        raise HTTPException(404)
    if (who := _signed_in(request, db)) is not None and demo_mode.is_demo_user(who):
        return _redirect("/")
    s = get_settings()

    def refuse(error: str, status: int):
        return _render(request, "login.html", status_code=status, error=error, user=None)

    demo_mode.cleanup(db)
    if demo_mode.active_count(db) >= s.demo_max_active:
        return refuse("The demo is very busy right now. Try again in a little while.", 503)
    if not demo_mode.limiter.allow(auth.client_ip(request)):
        return refuse("You have started several demos in the last hour. Try again later.", 429)
    user, ws, project = demo_mode.create_sandbox(db)
    usage.record("demo_created", ws.id)
    return _login_response(request, db, user, f"/p/{project.id}")


# --- sign up and invites -----------------------------------------------------------------------

@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, invite: str = "", db: Session = SessionDep):
    inv = auth.find_invite(db, invite) if invite else None
    if not get_settings().allow_signup and inv is None:
        return _redirect("/login", "Sign-up is by invite. Ask a workspace owner for an invite link.")
    return _render(request, "signup.html", invite=invite if inv else "", email=inv.email if inv else "",
                   locked_email=bool(inv and inv.email), user=None, providers=_providers(),
                   with_email=not _providers() or request.query_params.get("with") == "email", **terms.links())


@router.post("/signup", response_class=HTMLResponse)
def signup(request: Request, email: str = Form(""), name: str = Form(""), password: str = Form(""),
           invite: str = Form(""), agree_terms: str = Form(""), db: Session = SessionDep):
    inv = auth.find_invite(db, invite) if invite else None
    if not get_settings().allow_signup and inv is None:
        return _redirect("/login", "This invite link has expired or was already used." if invite else
                         "Sign-up is by invite. Ask a workspace owner for an invite link.")
    if inv and inv.email:
        email = inv.email
    ip = f"ip:{auth.client_ip(request)}"
    try:
        if signup_throttle.blocked(ip):
            raise ValueError("Too many new accounts from your network in the last hour. Try again later.")
        if terms.enabled() and not agree_terms:
            raise ValueError("Tick the box to agree to the terms before you create your account.")
        user = auth.create_user(db, email, password, name)
        signup_throttle.fail(ip)  # counts accounts made, not mistakes in the form
        audit.record(db, "account.created", request=request, actor=user, target=user.email,
                     via="invite" if inv else "open sign-up")
        if terms.enabled():
            terms.accept(db, user, request)
        # every new address proves it is theirs, invited or not: the inviting owner sees the invite link too, so
        # a link that names an address proves nothing about who reads that mailbox
        if mail.check_signups():
            user.email_confirmed_at = None
            _confirm_mail(db, user)
        if inv:
            audit.record(db, "invite.accepted", request=request, actor=user, workspace_id=inv.workspace_id,
                         target=user.email, role=inv.role)
            auth.accept_invite(db, inv, user)
        db.commit()
    except ValueError as e:
        db.rollback()
        return _render(request, "signup.html", status_code=400, error=str(e), invite=invite if inv else "",
                       email=email, name=name, locked_email=bool(inv and inv.email), user=None,
                       providers=_providers(), with_email=True, **terms.links())
    to = "/confirm-email" if user.email_confirmed_at is None else (
        f"/w/{db.get(Workspace, inv.workspace_id).slug}" if inv else "/")
    return _login_response(request, db, user, to)


@router.get("/terms/accept", response_class=HTMLResponse)
def terms_page(request: Request, db: Session = SessionDep):
    user = _signed_in(request, db)
    if user is None:
        return _redirect("/login")
    if auth.must_confirm_email(user):
        return _redirect("/confirm-email")
    if not terms.must_accept(user):
        return _redirect("/")
    return _render(request, "terms_accept.html", account=user.email, updated=user.terms_version is not None,
                   user=None, **terms.links())


@router.post("/terms/accept", response_class=HTMLResponse)
def terms_accept(request: Request, agree_terms: str = Form(""), db: Session = SessionDep):
    user = _signed_in(request, db)
    if user is None:
        return _redirect("/login")
    if not terms.must_accept(user):
        return _redirect("/")
    if not agree_terms:
        return _render(request, "terms_accept.html", status_code=400, account=user.email,
                       updated=user.terms_version is not None, user=None,
                       error="Tick the box to agree to the terms.", **terms.links())
    terms.accept(db, user, request)
    db.commit()
    return _redirect("/")


@router.get("/invite/{token}", response_class=HTMLResponse)
def invite_page(token: str, request: Request, db: Session = SessionDep):
    inv = auth.find_invite(db, token)
    if inv is None:
        return _render(request, "invite.html", status_code=404, inv=None, user=_signed_in(request, db))
    ws = db.get(Workspace, inv.workspace_id)
    user = _signed_in(request, db)
    if user and auth.member_role(db, user, ws.id):
        return _redirect(f"/w/{ws.slug}", f"You are already in {ws.name}.")
    return _render(request, "invite.html", inv=inv, invited_ws=ws, token=token, user=user)


@router.post("/invite/{token}")
def accept_invite(token: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    inv = auth.find_invite(db, token)
    if inv is None:
        return _redirect("/", "This invite link has expired or was already used.")
    ws = db.get(Workspace, inv.workspace_id)
    try:
        if inv.email and inv.email != user.email:
            raise ValueError(f"This invite is for {inv.email}. Log in with that address to accept it.")
        audit.record(db, "invite.accepted", request=request, actor=user, workspace_id=inv.workspace_id,
                     target=user.email, role=inv.role)
        auth.accept_invite(db, inv, user)
    except auth.AlreadyMember:
        db.rollback()
        return _redirect(f"/w/{ws.slug}", f"You are already in {ws.name}. The invite link was not used.")
    except ValueError as e:
        db.rollback()
        return _redirect(f"/invite/{token}", str(e))
    return _redirect(f"/w/{ws.slug}", f"Welcome to {ws.name}.")


# --- account ----------------------------------------------------------------------------------------

def _account(request: Request, db: Session, user: User, **extra):
    tokens = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.created_at.desc())).all()
    current = auth.sha256(request.cookies.get(auth.SESSION_COOKIE) or "")
    sessions = [dict(handle=auth.session_handle(s), device=auth.device_label(s.user_agent), created_at=s.created_at,
                     last_seen_at=s.last_seen_at, current=s.token_hash == current)
                for s in auth.live_sessions(db, user.id)]
    sessions.sort(key=lambda s: not s["current"])  # this device first
    return _render(request, "account.html", tokens=tokens, n_sessions=len(sessions), sessions=sessions,
                   memberships=auth.all_workspaces_for(db, user), base=auth.base_url(request),
                   ws_rows=account_web.workspace_rows(db, auth.all_workspaces_for(db, user), user.id),
                   manages_org=bool(org.manageable(db, user)),
                   plan=deletion.account_plan(db, user), two_factor_on=two_factor.is_on(user),
                   recovery_left=two_factor.recovery_left(db, user) if two_factor.is_on(user) else 0,
                   two_factor_possible=two_factor.can_set_up(),
                   tf_required=workspace_rules.requiring_two_factor(db, user),
                   tf_owned=workspace_rules.owned_requiring_two_factor(db, user) if two_factor.is_on(user) else [],
                   **_sign_in_context(request, db, user), **extra)


def _sign_in_context(request: Request, db: Session, user: User) -> dict:
    from app import social_login_web  # imports this module
    return social_login_web.account_context(request, db, user)


@router.get("/account", response_class=HTMLResponse)
def account(request: Request, user: User = WebUser, db: Session = SessionDep):
    extra = {}
    if (once := request.cookies.get(auth.ONCE_COOKIE)) and ":" in once:
        tid, _, raw = once.partition(":")
        tok = db.get(ApiToken, tid_) if (tid_ := _uuid_or_none(tid)) else None
        if tok is not None and tok.user_id == user.id and auth.sha256(raw) == tok.token_hash:
            extra = {"new_token": raw, "new_token_name": tok.name}
    resp = _account(request, db, user, **extra)
    auth.take_once_cookie(request, resp, "/account")
    return resp


def _uuid_or_none(value: str):
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


@router.post("/account/profile")
def account_profile(request: Request, name: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    user.name = name.strip()[:200] or None
    db.commit()
    return _redirect("/account", "Saved.")


@router.post("/account/password", response_class=HTMLResponse)
def account_password(request: Request, current: str = Form(""), new: str = Form(""), user: User = WebUser,
                     db: Session = SessionDep):
    if error := auth.wrong_password(request, user, current, "Your current password is not right."):
        return _account(request, db, user, pw_error=error)
    if problem := auth.password_problem(new):
        return _account(request, db, user, pw_error=problem)
    user.password_hash = auth.hash_password(new)
    auth.end_all_sessions(db, user.id, keep_token=request.cookies.get(auth.SESSION_COOKIE))
    email_links.end_open(db, user.id, "reset")  # a reset link mailed earlier must not undo this change
    audit.record(db, "account.password_changed", request=request, actor=user, target=user.email)
    db.commit()
    return _redirect("/account", "Password changed. Other devices are logged out.")


@router.post("/account/sessions/end")
def account_end_sessions(request: Request, user: User = WebUser, db: Session = SessionDep):
    auth.end_all_sessions(db, user.id, keep_token=request.cookies.get(auth.SESSION_COOKIE))
    audit.record(db, "account.sessions_ended", request=request, actor=user, target=user.email)
    db.commit()
    return _redirect("/account", "Logged out everywhere else.")


@router.post("/account/sessions/{handle}/end")
def account_end_session(handle: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    current = auth.sha256(request.cookies.get(auth.SESSION_COOKIE) or "")
    if current.startswith(handle.lower()):
        return _redirect("/account#sessions", "That is this device. Use Log out to leave it.")
    if not auth.end_session_by_handle(db, user.id, handle):
        return _redirect("/account#sessions", "That device was already logged out.")
    audit.record(db, "account.session_ended", request=request, actor=user, target=user.email)
    db.commit()
    return _redirect("/account#sessions", "That device is logged out.")


@router.post("/account/tokens", response_class=HTMLResponse)
def account_new_token(request: Request, name: str = Form(""), scope: str = Form("read"), user: User = WebUser,
                      db: Session = SessionDep):
    if scope not in ("read", "write"):
        scope = "read"
    tok, raw = auth.create_token(db, user, name or "API token", scope)
    audit.record(db, "token.created", request=request, actor=user, target=tok.name, scope=tok.scope, prefix=tok.prefix)
    db.commit()
    resp = _redirect("/account#tokens")
    auth.set_once_cookie(resp, request, "/account", f"{tok.id}:{raw}")
    return resp


@router.post("/account/tokens/{token_id}/delete")
def account_delete_token(token_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    tok = db.get(ApiToken, token_id)
    if tok is None or tok.user_id != user.id:
        raise HTTPException(404, "token not found")
    db.delete(tok)
    audit.record(db, "token.revoked", request=request, actor=user, target=tok.name, scope=tok.scope, prefix=tok.prefix)
    db.commit()
    return _redirect("/account", f"Revoked “{tok.name}”. Anything using it stops working now.")


DELETE_ACCOUNT_PHRASE = "delete my account"


@router.post("/account/delete", response_class=HTMLResponse)
def account_delete(request: Request, password: str = Form(""), confirm: str = Form(""), code: str = Form(""),
                   user: User = WebUser,
                   db: Session = SessionDep):
    if confirm.strip().lower() != DELETE_ACCOUNT_PHRASE:
        return _account(request, db, user, del_error=f"Type “{DELETE_ACCOUNT_PHRASE}” to confirm.")
    if error := auth.wrong_password(request, user, password):
        return _account(request, db, user, del_error=error)
    if two_factor.is_on(user) and two_factor.check(db, user, code) is None:
        db.commit()  # keeps a recovery code or app code from working twice; nothing else changed
        return _account(request, db, user, del_error="The two-factor code isn't right.")
    try:
        plan = deletion.delete_account(db, user, request=request)
    except ValueError as e:
        db.rollback()
        return _account(request, db, user, del_error=str(e))
    db.commit()
    n = len(plan.deleted_with_account)
    resp = _redirect("/login", "Your account was deleted" + (f", with {n} workspace{'s' if n != 1 else ''}." if n else "."))
    auth.clear_session_cookie(resp)
    return resp


# --- workspace settings: export and delete ------------------------------------------------------------------

@router.get("/w/{slug}/settings", response_class=HTMLResponse)
def workspace_settings(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    from app import email_web, report_settings_web, share_web
    return _render(request, "workspace_settings.html", ws=ws, counts=deletion.workspace_counts(db, ws),
                   can_import=workspace_import.is_empty(db, ws), import_max_mb=get_settings().import_max_mb,
                   **email_web.workspace_context(db, ws),
                   **workspace_rules.settings_context(request, db, ws, user),
                   **share_web.settings_context(request, db, ws),
                   **report_settings_web.settings_context(request, db, ws))


@router.get("/w/{slug}/export")
def workspace_export(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    return export.export_response(db, request, ws, user)


@router.post("/w/{slug}/import", response_class=HTMLResponse)
def workspace_import_(slug: str, request: Request, file: UploadFile = File(None), add_members: str = Form(""),
                            action: str = Form("check"), user: User = WebUser, db: Session = SessionDep):
    """Load a workspace export into this empty workspace. "check" reads the file and shows what would come in;
    "import" does it. Nothing is written unless the whole file checks out."""
    ws = _ws(request, db, slug, "owner")
    dry = action != "import"
    try:
        if file is None:
            raise workspace_import.ImportProblem("Choose the export's .zip file first.")
        data = workspace_import.read_upload(file)
        res = workspace_import.run(db, ws, data, user, add_members=bool(add_members), dry_run=dry, request=request)
    except workspace_import.ImportProblem as e:
        db.rollback()
        return _render(request, "workspace_import.html", status_code=422, ws=ws, error=e.message, res=None,
                       label=workspace_import.count_label)
    if dry:
        db.rollback()
        return _render(request, "workspace_import.html", ws=ws, res=res, add_members=bool(add_members), error=None,
                       label=workspace_import.count_label)
    db.commit()
    return _render(request, "workspace_import.html", ws=ws, res=res, add_members=bool(add_members), error=None,
                       label=workspace_import.count_label)


@router.post("/w/{slug}/delete")
def workspace_delete(slug: str, request: Request, confirm: str = Form(""), user: User = WebUser,
                     db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    if confirm.strip() != ws.slug:
        return _redirect(f"/w/{slug}/settings", f"Type the workspace's short name, {ws.slug}, to delete it.")
    if problem := deletion.plan_problem(db, ws):
        return _redirect(f"/w/{slug}/settings", problem)
    name = ws.name
    deletion.delete_workspace(db, ws, request=request, actor=user)
    db.commit()
    return _redirect("/?all=1", f"Deleted {name} and everything in it.")


# --- workspace members ------------------------------------------------------------------------------------

def _members_page(request: Request, db: Session, ws: Workspace, **extra):
    members = db.scalars(select(WorkspaceMember).join(User, User.id == WorkspaceMember.user_id)
                         .where(WorkspaceMember.workspace_id == ws.id, User.service_workspace_id.is_(None))
                         .order_by(WorkspaceMember.created_at)).all()
    extra.setdefault("service_accounts", service_accounts.for_workspace(db, ws.id))
    invites = db.scalars(select(WorkspaceInvite).where(
        WorkspaceInvite.workspace_id == ws.id, WorkspaceInvite.accepted_at.is_(None),
        WorkspaceInvite.expires_at > auth.now()).order_by(WorkspaceInvite.created_at.desc())).all()
    st = getattr(request.state, "plan_state", None)
    if request.state.role == "owner":
        extra.setdefault("not_applied", roles_web.not_applied(db, ws, st))
    return _render(request, "members.html", ws=ws, members=members, invites=invites, roles=auth.ROLES,
                   owners=auth.owner_count(db, ws.id), mail_on=mail.enabled(),
                   custom_roles=roles_web.custom_roles(db, ws.id), permissions=auth.PERMISSIONS,
                   custom_allowed=billing.allows(db, ws, "custom_roles", st), **extra)


@router.get("/w/{slug}/members", response_class=HTMLResponse)
def members(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "viewer")
    extra = {}
    if request.state.role == "owner" and (once := request.cookies.get(auth.ONCE_COOKIE)) and ":" in once:
        iid, _, raw = once.partition(":")
        inv = db.get(WorkspaceInvite, iid_) if (iid_ := _uuid_or_none(iid)) else None
        if inv is not None and inv.workspace_id == ws.id and auth.find_invite(db, raw) is inv:
            extra = {"invite_link": f"{auth.base_url(request)}/invite/{raw}", "invite_obj": inv}
    resp = _members_page(request, db, ws, **extra)
    auth.take_once_cookie(request, resp, f"/w/{slug}/members")
    return resp


@router.post("/w/{slug}/members/invite", response_class=HTMLResponse)
def invite(slug: str, request: Request, email: str = Form(""), role: str = Form("editor"), notify: str = Form(""),
           user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    email_n = auth.normalize_email(email)
    existing = db.scalar(select(User).where(User.email == email_n)) if email_n else None
    try:
        if existing is not None and auth.member_role(db, existing, ws.id):
            return _redirect(f"/w/{slug}/members", f"{existing.email} is already a member.")
        in_doubt = existing is not None and auth.address_in_doubt(existing)
        if existing is not None and not in_doubt:  # already has an account here: add them straight away
            if existing.is_service:
                return _redirect(f"/w/{slug}/members", "That address belongs to a service account.")
            if problem := workspace_rules.join_problem(ws, existing.email):
                return _redirect(f"/w/{slug}/members", problem)
            if problem := billing.member_limit_problem(db, ws, role=role):
                return _redirect(f"/w/{slug}/members", problem)
            auth.add_member(db, ws.id, existing.id, role)
            audit.record(db, "member.added", request=request, actor=user, workspace_id=ws.id,
                         target=existing.email, role=role)
            told = ""
            if notify and invite_mail.problem(db, ws) is None:
                invite_mail.send_added(db, request, ws, user, existing, role)
                told = " They'll get an email saying so."
            db.commit()
            return _redirect(f"/w/{slug}/members", f"Added {existing.email} as {role}.{told}")
        if problem := billing.member_limit_problem(db, ws, counting_invites=True, role=role):
            return _redirect(f"/w/{slug}/members", problem)
        inv, raw = auth.create_invite(db, ws.id, role, user, email_n or None)
        audit.record(db, "invite.created", request=request, actor=user, workspace_id=ws.id,
                     target=inv.email or "anyone with the link", role=role)
        msg = (f"{inv.email} has an account here, but nobody has checked that the address is theirs. Send them the "
               "link below to join.") if in_doubt else None
        if notify and inv.email:
            if why := invite_mail.problem(db, ws):
                msg = f"Made the invite but didn't email it. {why}"
            else:
                invite_mail.send_invite(db, request, ws, user, inv, raw)
                msg = f"Emailed the invite to {inv.email}. The link is below too, in case it doesn't arrive."
        db.commit()
    except ValueError as e:
        return _redirect(f"/w/{slug}/members", str(e))
    resp = _redirect(f"/w/{slug}/members", msg) if msg else _redirect(f"/w/{slug}/members")
    auth.set_once_cookie(resp, request, f"/w/{slug}/members", f"{inv.id}:{raw}")
    return resp


@router.post("/w/{slug}/members/{user_id}/role")
def change_role(slug: str, user_id: uuid.UUID, request: Request, role: str = Form(...), user: User = WebUser,
                db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    auth.lock_workspace(db, ws.id)  # two owners demoting each other at once must not leave none
    m = db.get(WorkspaceMember, (ws.id, user_id))
    custom = None
    if role.startswith("custom:"):  # a custom role (step 74, app/roles_web.py): a viewer who has it
        billing.require(db, ws, "custom_roles", getattr(request.state, "plan_state", None))
        custom = db.get(CustomRole, rid) if (rid := _uuid_or_none(role[7:])) else None
        if custom is None or custom.workspace_id != ws.id:
            raise HTTPException(404, "role not found")
        role = "viewer"
    if m is None or role not in auth.ROLES:
        raise HTTPException(404, "member not found")
    if m.user.is_service:
        return _redirect(f"/w/{slug}/service-accounts", "Change a service account's role on this page.")
    if problem := org.role_change_problem(db, ws, m, role, self_=user_id == user.id):
        return _redirect(f"/w/{slug}/members", problem)
    old, old_custom = m.role, m.custom_role_id
    m.role, m.custom_role_id = role, custom.id if custom else None
    if (old, old_custom) != (m.role, m.custom_role_id):
        m.paused_role = None  # an owner set the role by hand, so there is nothing to give back later
        extra = {"custom_role": custom.name} if custom else {}
        audit.record(db, "member.role_changed", request=request, actor=user, workspace_id=ws.id,
                     target=m.user.email, old_role=old, new_role=role, **extra)
    db.commit()
    return _redirect(f"/w/{slug}/members", f"{m.user.email} is now {custom.name if custom else role}.")


@router.post("/w/{slug}/members/{user_id}/remove")
def remove_member(slug: str, user_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    leaving_self = user_id == user.id
    ws = _ws(request, db, slug, "viewer" if leaving_self else "owner")
    auth.lock_workspace(db, ws.id)
    m = db.get(WorkspaceMember, (ws.id, user_id))
    if m is None:
        raise HTTPException(404, "member not found")
    if m.user.is_service:
        return _redirect(f"/w/{slug}/service-accounts", "Remove a service account on this page.")
    if problem := org.removal_problem(db, ws, m, self_=leaving_self):
        return _redirect(f"/w/{slug}/members", problem)
    email = m.user.email
    audit.record(db, "member.left" if leaving_self else "member.removed", request=request, actor=user,
                 workspace_id=ws.id, target=email, role=m.role)
    auth.forget_project_access(db, ws.id, user_id)
    db.delete(m)
    db.commit()
    if leaving_self:
        return _redirect("/?all=1", f"You left {ws.name}.")
    return _redirect(f"/w/{slug}/members", f"Removed {email}.")


@router.post("/w/{slug}/invites/{invite_id}/revoke")
def revoke_invite(slug: str, invite_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    inv = db.get(WorkspaceInvite, invite_id)
    if inv is None or inv.workspace_id != ws.id:
        raise HTTPException(404, "invite not found")
    audit.record(db, "invite.revoked", request=request, actor=user, workspace_id=ws.id,
                 target=inv.email or "anyone with the link", role=inv.role)
    db.delete(inv)
    db.commit()
    return _redirect(f"/w/{slug}/members", "Invite link revoked.")


# --- audit log ---------------------------------------------------------------------------------------------
# Filters and CSV export (app/log_tools.py) are the billing feature "log_tools": Team and Business on the hosted
# service, always on a self-hosted server. Without it the pages show the newest entries, unfiltered.

def _log_filter(request: Request, db: Session, ws: Workspace) -> tuple[log_tools.LogFilter | None, bool]:
    allowed = billing.allows(db, ws, "log_tools", getattr(request.state, "plan_state", None))
    return (log_tools.LogFilter.from_request(request) if allowed else None), allowed


def _people(db: Session, ws: Workspace) -> list[str]:
    return list(db.scalars(select(User.email).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == ws.id).order_by(User.email)))


@router.get("/w/{slug}/audit", response_class=HTMLResponse)
def audit_log(slug: str, request: Request, before: int | None = None, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    f, tools = _log_filter(request, db, ws)
    events = audit.for_workspace(db, ws.id, limit=101, before=before, filt=f)
    more = len(events) > 100
    events = events[:100]
    return _render(request, "audit.html", ws=ws, events=events, label=audit.label,
                   older=events[-1].id if more else None, f=f, log_tools=tools, people=_people(db, ws) if tools else [],
                   whats=sorted(audit.LABELS.items(), key=lambda kv: kv[1]))


@router.get("/w/{slug}/audit.csv")
def audit_log_csv(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    billing.require(db, ws, "log_tools", getattr(request.state, "plan_state", None))
    f = log_tools.LogFilter.from_request(request)
    events = log_tools.all_rows(lambda before, limit: audit.for_workspace(db, ws.id, limit=limit, before=before, filt=f))
    audit.record(db, "log.exported", request=request, actor=user, workspace_id=ws.id, target="Activity log",
                 entries=len(events), filter=f.query or None)
    db.commit()
    rows = ((e.created_at.isoformat(), audit.label(e.action), e.action, e.target, e.actor_email,
             "; ".join(f"{k}: {v}" for k, v in e.details.items()), e.ip) for e in events)
    return log_tools.csv_response(f"{ws.slug}-activity-log.csv",
                                  ["when_utc", "what", "action", "target", "who", "details", "ip"], rows)


@router.get("/w/{slug}/access", response_class=HTMLResponse)
def transcript_access_log(slug: str, request: Request, before: int | None = None, transcript: uuid.UUID | None = None,
                          user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    f, tools = _log_filter(request, db, ws)
    views = access_log.for_workspace(db, ws.id, limit=101, before=before, transcript_id=transcript, filt=f)
    more = len(views) > 100
    views = views[:100]
    return _render(request, "access.html", ws=ws, views=views, transcript=transcript,
                   older=views[-1].id if more else None, f=f, log_tools=tools, people=_people(db, ws) if tools else [],
                   whats=list(access_log.VIAS.items()))


@router.get("/w/{slug}/access.csv")
def transcript_access_log_csv(slug: str, request: Request, transcript: uuid.UUID | None = None,
                              user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    billing.require(db, ws, "log_tools", getattr(request.state, "plan_state", None))
    f = log_tools.LogFilter.from_request(request)
    views = log_tools.all_rows(lambda before, limit: access_log.for_workspace(
        db, ws.id, limit=limit, before=before, transcript_id=transcript, filt=f))
    audit.record(db, "log.exported", request=request, actor=user, workspace_id=ws.id, target="Transcript access log",
                 entries=len(views), filter=f.query or None)
    db.commit()
    rows = ((v.created_at.isoformat(), v.transcript_title, v.transcript_id, v.actor_email, v.via, v.ip) for v in views)
    return log_tools.csv_response(f"{ws.slug}-transcript-access-log.csv",
                                  ["when_utc", "transcript", "transcript_id", "who", "how", "ip"], rows)

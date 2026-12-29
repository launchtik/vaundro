"""Pages for sign-in with Google, Apple and GitHub (provider side in app/social_login.py).

- ``/auth/{provider}/start``: the buttons on the log-in and sign-up pages.
- ``/auth/{provider}/callback``: a known provider account logs in; a new one links to an account with the same address
  when the provider says the address is verified and the account's own address was checked too (``User.email_proven``:
  never by an install without email, where the password comes first), or is still waiting for that check, which the
  provider has then done (``_claim``: what the sign-up set stops working); with no account there, it goes to
  ``/signup/continue``, which makes an account only where sign-up is open or an invite allows it.
- ``/auth/{provider}/link`` and ``/auth/{provider}/confirm`` (account page): link another provider (password or a
  provider sign-in first), and, for an account with no password, sign in with its provider again to stand in for the
  password for ten minutes. Two-factor sign-in still asks for its code after a provider sign-in.
"""
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import audit, auth, mail, social_login, terms, two_factor
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import User, UserIdentity, Workspace
from app.web import WebUser, _redirect, _render
from app.web_auth import (_login_response, _reset_mail, _safe_next, _security_mail, _signed_in, link_throttle,
                          signup_throttle)

router = APIRouter(include_in_schema=False)
APPLE_CALLBACK = "/auth/apple/callback"  # Apple posts to it from its own site: main.same_origin_writes lets it in
CONFIRM_FIRST = "Confirm it's you first: sign in again with your provider under Sign-in methods."


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _provider(provider: str) -> str | None:
    return provider if provider in social_login.PROVIDERS and social_login.configured(provider) else None


def _state_response(request: Request, provider: str, url: str, cookie: str):
    resp = _redirect(url)
    # Apple's answer is a post from appleid.apple.com, which carries only a SameSite=None cookie
    apple = provider == "apple"
    resp.set_cookie(social_login.STATE_COOKIE, cookie, max_age=social_login.STATE_SECONDS, httponly=True,
                    samesite="none" if apple else "lax", secure=apple or auth._cookie_secure(request),
                    path=f"/auth/{provider}/callback")
    return resp


def buttons() -> list[dict]:
    return [{"id": p, "label": social_login.LABELS[p]} for p in social_login.enabled()]


def identities(db: Session, user: User) -> list[UserIdentity]:
    return list(db.scalars(select(UserIdentity).where(UserIdentity.user_id == user.id).order_by(UserIdentity.created_at)))


def recently_confirmed(request: Request, user: User) -> bool:
    d = social_login.unsealed(request.cookies.get(social_login.CONFIRM_COOKIE), social_login.CONFIRM_PURPOSE)
    return bool(d and d.get("u") == user.id.hex)


def account_context(request: Request, db: Session, user: User) -> dict:
    linked = identities(db, user)
    have = {i.provider for i in linked}
    return {"sign_in_links": [dict(id=i.provider, label=social_login.LABELS[i.provider], email=i.email,
                                   created_at=i.created_at,
                                   can_unlink=bool(user.password_hash) or len(linked) > 1) for i in linked],
            "sign_in_more": [b for b in buttons() if b["id"] not in have],
            "has_password": bool(user.password_hash), "confirmed": recently_confirmed(request, user),
            "mail_on": mail.enabled(),
            "confirm_with": [dict(id=i.provider, label=social_login.LABELS[i.provider]) for i in linked
                             if social_login.configured(i.provider)]}


# --- starting -------------------------------------------------------------------------------------

@router.get("/auth/{provider}/start")
def start(provider: str, request: Request, next: str = "", invite: str = "", db: Session = SessionDep):
    if _provider(provider) is None:
        return _redirect("/login")
    if _signed_in(request, db):
        return _redirect(_safe_next(next))
    url, cookie = social_login.start(provider, _base(request), next_url=_safe_next(next, ""), invite=invite[:200])
    return _state_response(request, provider, url, cookie)


@router.post("/auth/{provider}/link")
def start_link(provider: str, request: Request, password: str = Form(""), user: User = WebUser,
               db: Session = SessionDep):
    if _provider(provider) is None:
        return _redirect("/account#sign-in")
    # linking another way in is as strong as a password change, so a stolen session alone can't do it
    if error := auth.wrong_password(request, user, password):
        return _redirect("/account#sign-in", error)
    url, cookie = social_login.start(provider, _base(request), purpose="link", user_id=user.id.hex)
    return _state_response(request, provider, url, cookie)


@router.post("/auth/{provider}/confirm")
def start_confirm(provider: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    if _provider(provider) is None:
        return _redirect("/account#sign-in")
    url, cookie = social_login.start(provider, _base(request), purpose="confirm", user_id=user.id.hex)
    return _state_response(request, provider, url, cookie)


# --- coming back ----------------------------------------------------------------------------------

@router.get("/auth/{provider}/callback")
def callback(provider: str, request: Request, code: str = "", state: str = "", error: str = "",
             db: Session = SessionDep):
    if provider == "apple":
        return _redirect("/login")
    return _callback(provider, request, db, code, state, error)


@router.post(APPLE_CALLBACK)
def apple_callback(request: Request, code: str = Form(""), state: str = Form(""), error: str = Form(""),
                   user: str = Form(""), db: Session = SessionDep):
    return _callback("apple", request, db, code, state, error, apple_user=user)


def _back(st: dict | None, msg: str):
    if st and st.get("purpose") in ("link", "confirm"):
        to = "/account#sign-in"
    else:
        to = f"/signup?invite={st['invite']}" if st and st.get("invite") else "/login"
    return _redirect(to, msg)


def _callback(provider: str, request: Request, db: Session, code: str, state: str, error: str, apple_user: str = ""):
    label = social_login.LABELS.get(provider, provider)
    if _provider(provider) is None:
        return _redirect("/login")
    try:
        st = social_login.read_state(request.cookies.get(social_login.STATE_COOKIE), provider, state)
    except social_login.SignInError as e:
        return _redirect("/login", str(e))
    if error:  # the person cancelled, or the provider refused
        return _back(st, f"Signing in with {label} was cancelled.")
    try:
        profile = social_login.finish(provider, code, st, _base(request), apple_user)
    except social_login.SignInError as e:
        return _back(st, str(e))
    email = auth.normalize_email(profile.email or "") if profile.email else None
    ident = db.scalar(select(UserIdentity).where(UserIdentity.provider == provider,
                                                 UserIdentity.subject == profile.subject))

    if st.get("purpose") in ("link", "confirm"):
        user = _signed_in(request, db)
        if user is None or user.id.hex != st.get("u"):
            return _redirect("/login", "Log in again, then try that from your account page.")
        if st["purpose"] == "confirm":
            if ident is None or ident.user_id != user.id:
                return _back(st, f"That {label} account isn't linked to this account.")
            resp = _redirect("/account#sign-in", "Confirmed. For the next ten minutes you can change your sign-in "
                                                 "settings without a password.")
            resp.set_cookie(social_login.CONFIRM_COOKIE,
                            social_login.sealed({"u": user.id.hex}, social_login.CONFIRM_PURPOSE,
                                                social_login.CONFIRM_SECONDS),
                            max_age=social_login.CONFIRM_SECONDS, httponly=True, samesite="lax",
                            secure=auth._cookie_secure(request), path="/")
            return resp
        if ident is not None:
            return _back(st, f"That {label} account is already linked to "
                             f"{'this' if ident.user_id == user.id else 'another'} account.")
        if db.scalar(select(UserIdentity.id).where(UserIdentity.user_id == user.id, UserIdentity.provider == provider)):
            return _back(st, f"This account already has a {label} account linked. Unlink it first.")
        _link(request, db, user, provider, profile.subject, email, how="from the account page")
        db.commit()
        return _redirect("/account#sign-in", f"{label} is linked. You can log in with it now.")

    user = None
    if ident is not None:
        user = db.get(User, ident.user_id)
        ident.last_used_at = auth.now()
    else:
        if not email or not profile.email_verified or not auth.valid_email(email):
            return _back(st, f"Your {label} account has no verified email address, so it can't be used to sign in. "
                             "Verify one with " + label + " first, or use email.")
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            return _to_signup(request, db, st, provider, profile.subject, email, profile.name)
        if user.is_service:
            return _back(st, "That address belongs to a service account, which can't sign in.")
        if auth.must_confirm_email(user):
            _claim(request, db, user, provider, profile.name)
        if not user.email_proven:  # an unchecked sign-up could be someone else's claim on the address
            return _back(st, "There's already an account with this address, and nobody has checked the address is "
                             f"theirs. Log in with its password, then link {label} on your account page. " +
                             ("Or reset the password by email first." if mail.enabled() else
                              "If you didn't make it, ask whoever runs this server."))
        _link(request, db, user, provider, profile.subject, email, how="first sign-in with a matching verified email")
    if user is None or user.is_service:
        return _redirect("/login", "That account can't sign in.")
    return _log_in(request, db, user, provider, _safe_next(st.get("next")))


def _claim(request: Request, db: Session, user: User, provider: str, name: str | None) -> None:
    """An account still waiting for its email check goes to the person whose address the provider has just checked.
    Whoever signed up may be someone else, so nothing they set still works: password, sessions, tokens, linked
    providers, agreement to the terms."""
    db.execute(delete(UserIdentity).where(UserIdentity.user_id == user.id))
    auth.end_all_sessions(db, user.id)
    auth.end_tokens(db, user.id)
    user.password_hash, user.name = None, (name or "").strip()[:200] or None
    user.terms_version = user.terms_accepted_at = None
    user.email_confirmed_at = auth.now()
    audit.record(db, "account.email_confirmed", request=request, actor=user, target=user.email, provider=provider)


def _link(request: Request, db: Session, user: User, provider: str, subject: str, email: str | None, how: str):
    label = social_login.LABELS[provider]
    db.add(UserIdentity(user_id=user.id, provider=provider, subject=subject, email=email, last_used_at=auth.now()))
    audit.record(db, "account.sign_in_linked", request=request, actor=user, target=user.email, provider=provider,
                 how=how)
    _security_mail(db, user, f"{label} can now log in to your account",
                   f"Your account was linked to a {label} account ({email or 'no email shown'}), so it can be used "
                   "to log in. You can unlink it on your account page.")


def _log_in(request: Request, db: Session, user: User, provider: str, to: str):
    ip = auth.client_ip(request)
    if two_factor.is_on(user):  # the provider stands in for the password, not for the second step
        raw = two_factor.start_challenge(db, user, to, request.headers.get("user-agent"))
        db.commit()
        resp = _redirect("/login/code")
        two_factor.set_challenge_cookie(resp, request, raw)
        resp.delete_cookie(social_login.STATE_COOKIE, path=f"/auth/{provider}/callback")
        return resp
    audit.record(db, "login.success", ip=ip, actor=user, target=user.email,
                 device=auth.device_label(request.headers.get("user-agent")), via=provider)
    db.commit()
    resp = _login_response(request, db, user, to)
    resp.delete_cookie(social_login.STATE_COOKIE, path=f"/auth/{provider}/callback")
    return resp


# --- a new account from a provider ------------------------------------------------------------------

def _signup_allowed(db: Session, invite: str):
    """(allowed, the invite) for making a new account."""
    inv = auth.find_invite(db, invite) if invite else None
    return get_settings().allow_signup or inv is not None, inv


def _to_signup(request, db, st, provider, subject, email, name):
    if not auth.user_count(db):
        return _redirect("/setup")
    allowed, inv = _signup_allowed(db, st.get("invite", ""))
    if not allowed:
        return _back(st, "There's no account with that address, and sign-up here is by invite. "
                         "Ask a workspace owner for an invite link.")
    if inv and inv.email and inv.email != email:
        return _back(st, f"This invite is for {inv.email}. Sign in with an account that uses that address.")
    resp = _redirect("/signup/continue")
    resp.set_cookie(social_login.SIGNUP_COOKIE,
                    social_login.sealed({"p": provider, "sub": subject, "email": email, "name": name or "",
                                         "invite": st.get("invite", ""), "next": st.get("next", "")},
                                        social_login.SIGNUP_PURPOSE, social_login.STATE_SECONDS),
                    max_age=social_login.STATE_SECONDS, httponly=True, samesite="lax",
                    secure=auth._cookie_secure(request), path="/signup/continue")
    return resp


def _pending(request: Request) -> dict | None:
    d = social_login.unsealed(request.cookies.get(social_login.SIGNUP_COOKIE), social_login.SIGNUP_PURPOSE)
    return d if d and _provider(d.get("p", "")) else None


@router.get("/signup/continue", response_class=HTMLResponse)
def signup_continue_page(request: Request, db: Session = SessionDep):
    d = _pending(request)
    if d is None:
        return _redirect("/login", "That sign-up took too long. Try again.")
    return _render(request, "signup_provider.html", provider=social_login.LABELS[d["p"]], email=d["email"],
                   name=d["name"], user=None, **terms.links())


@router.post("/signup/continue", response_class=HTMLResponse)
def signup_continue(request: Request, name: str = Form(""), agree_terms: str = Form(""), db: Session = SessionDep):
    d = _pending(request)
    if d is None:
        return _redirect("/login", "That sign-up took too long. Try again.")
    label = social_login.LABELS[d["p"]]
    allowed, inv = _signup_allowed(db, d.get("invite", ""))
    if not allowed or (inv and inv.email and inv.email != d["email"]):
        return _redirect("/login", "This invite link has expired or was already used." if d.get("invite") else
                         "Sign-up is by invite. Ask a workspace owner for an invite link.")
    ip = f"ip:{auth.client_ip(request)}"
    try:
        if signup_throttle.blocked(ip):
            raise ValueError("Too many new accounts from your network in the last hour. Try again later.")
        if terms.enabled() and not agree_terms:
            raise ValueError("Tick the box to agree to the terms before you create your account.")
        if db.scalar(select(UserIdentity.id).where(UserIdentity.provider == d["p"], UserIdentity.subject == d["sub"])):
            raise ValueError(f"That {label} account is already linked to an account. Log in instead.")
        user = auth.create_user(db, d["email"], None, name or d["name"])
        user.email_confirmed_at = auth.now()  # the provider checked the address (User.email_proven)
        signup_throttle.fail(ip)
        db.add(UserIdentity(user_id=user.id, provider=d["p"], subject=d["sub"], email=d["email"],
                            last_used_at=auth.now()))
        audit.record(db, "account.created", request=request, actor=user, target=user.email,
                     via=("invite" if inv else "open sign-up") + f" with {label}")
        if terms.enabled():
            terms.accept(db, user, request)
        if inv:
            audit.record(db, "invite.accepted", request=request, actor=user, workspace_id=inv.workspace_id,
                         target=user.email, role=inv.role)
            auth.accept_invite(db, inv, user)
        audit.record(db, "login.success", request=request, actor=user, target=user.email,
                     device=auth.device_label(request.headers.get("user-agent")), via=d["p"])
        db.commit()
    except ValueError as e:
        db.rollback()
        return _render(request, "signup_provider.html", status_code=400, error=str(e), provider=label,
                       email=d["email"], name=name, user=None, **terms.links())
    to = f"/w/{db.get(Workspace, inv.workspace_id).slug}" if inv else _safe_next(d.get("next"))
    resp = _login_response(request, db, user, to)
    resp.delete_cookie(social_login.SIGNUP_COOKIE, path="/signup/continue")
    return resp


# --- account page --------------------------------------------------------------------------------------

@router.post("/account/sign-in/{provider}/unlink")
def unlink(provider: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ident = db.scalar(select(UserIdentity).where(UserIdentity.user_id == user.id, UserIdentity.provider == provider))
    if ident is None:
        return _redirect("/account#sign-in", "That wasn't linked.")
    count = db.scalar(select(func.count()).select_from(UserIdentity).where(UserIdentity.user_id == user.id))
    if not user.password_hash and count <= 1:  # never leave an account with no way in
        return _redirect("/account#sign-in", "This is your only way to log in. Set a password or link another "
                                             "account first.")
    label = social_login.LABELS.get(provider, provider)
    db.delete(ident)
    audit.record(db, "account.sign_in_unlinked", request=request, actor=user, target=user.email, provider=provider)
    _security_mail(db, user, f"{label} was unlinked from your account",
                   f"{label} can no longer be used to log in to your account.")
    db.commit()
    return _redirect("/account#sign-in", f"{label} is unlinked.")


@router.post("/account/password/link")
def password_link(request: Request, user: User = WebUser, db: Session = SessionDep):
    """An account with no password gets one the way a forgotten one is reset: a link to its own mailbox."""
    if user.password_hash or not mail.enabled():
        return _redirect("/account#password")
    if link_throttle.blocked(f"e:{user.email}"):
        return _redirect("/account#password", "Too many emails asked for. Wait 15 minutes and try again.")
    link_throttle.fail(f"e:{user.email}")
    _reset_mail(db, user)
    db.commit()
    return _redirect("/account#password", f"We've emailed {user.email} a link to choose a password.")


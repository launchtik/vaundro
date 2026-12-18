"""Account pages for two-factor sign-in: turn it on with an authenticator app, recovery codes,
turn it off. The log-in step itself (/login/code) is in web_auth."""
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, auth, two_factor, workspace_rules
from app.api.deps import SessionDep
from app.models import User
from app.web import WebUser, _redirect, _render
from app.web_auth import _account, _security_mail

router = APIRouter(include_in_schema=False)

HOME = "/account#two-factor"


def _code_ok(request: Request, db: Session, user: User, code: str) -> str | None:
    """An error message, or None when ``code`` is a right code (which is then used up)."""
    key = f"u:{user.id}"
    if two_factor.code_throttle.blocked(key):
        return "Too many wrong codes. Wait 15 minutes and try again."
    if two_factor.check(db, user, code) is None:
        two_factor.code_throttle.fail(key)
        audit.record(db, "account.2fa_code_wrong", request=request, actor=user, target=user.email)
        db.commit()
        return "That code isn't right. Type the code your authenticator app shows now, or a recovery code."
    two_factor.code_throttle.reset(key)
    return None


def _setup_page(request: Request, user: User, secret: str, status_code: int = 200, error: str | None = None):
    uri = two_factor.otpauth_uri(secret, user.email)
    return _render(request, "two_factor_setup.html", status_code=status_code, qr=two_factor.qr_svg(uri),
                   key=two_factor.grouped(secret), error=error)


def _codes_page(request: Request, codes: list[str], first: bool):
    return _render(request, "two_factor_codes.html", codes=codes, first=first, codes_text="\n".join(codes))


@router.post("/account/2fa/setup", response_class=HTMLResponse)
def setup(request: Request, password: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    if two_factor.is_on(user):
        return _redirect(HOME, "Two-factor sign-in is already on.")
    if not auth.verify_password(user, password):
        return _account(request, db, user, tf_error="Your password is not right.")
    try:
        two_factor.begin_setup(user)
    except two_factor.TwoFactorError as e:
        return _account(request, db, user, tf_error=str(e))
    db.commit()
    return _redirect("/account/2fa")


@router.get("/account/2fa", response_class=HTMLResponse)
def setup_page(request: Request, user: User = WebUser, db: Session = SessionDep):
    if two_factor.is_on(user):
        return _redirect(HOME)
    secret = two_factor.pending_secret(user)
    if secret is None:
        return _redirect(HOME, "Start by typing your password under Two-factor sign-in.")
    return _setup_page(request, user, secret)


@router.post("/account/2fa/enable", response_class=HTMLResponse)
def enable(request: Request, code: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    if two_factor.is_on(user):
        return _redirect(HOME, "Two-factor sign-in is already on.")
    key = f"u:{user.id}"
    if two_factor.code_throttle.blocked(key):
        return _redirect(HOME, "Too many wrong codes. Wait 15 minutes and try again.")
    try:
        codes = two_factor.finish_setup(db, user, code)
    except two_factor.TwoFactorError as e:
        two_factor.code_throttle.fail(key)
        secret = two_factor.pending_secret(user)
        if secret is None:
            return _redirect(HOME, str(e))
        return _setup_page(request, user, secret, status_code=400, error=str(e))
    two_factor.code_throttle.reset(key)
    # other devices logged in with the password alone; they now need the code too
    auth.end_all_sessions(db, user.id, keep_token=request.cookies.get(auth.SESSION_COOKIE))
    auth.end_tokens(db, user.id)  # made with the password alone
    audit.record(db, "account.2fa_enabled", request=request, actor=user, target=user.email)
    _security_mail(db, user, "Two-factor sign-in is on",
                   "Two-factor sign-in was turned on for your account. From now on you need a code from your "
                   "authenticator app, or a recovery code, to log in. Your API tokens were revoked: make new ones "
                   "on your account page.")
    db.commit()
    return _codes_page(request, codes, first=True)


@router.post("/account/2fa/cancel")
def cancel(request: Request, user: User = WebUser, db: Session = SessionDep):
    if not two_factor.is_on(user):
        user.totp_secret = None
        db.commit()
    return _redirect(HOME)


@router.post("/account/2fa/recovery-codes", response_class=HTMLResponse)
def new_codes(request: Request, code: str = Form(""), user: User = WebUser, db: Session = SessionDep):
    if not two_factor.is_on(user):
        return _redirect(HOME)
    if error := _code_ok(request, db, user, code):
        return _account(request, db, user, tf_error=error)
    codes = two_factor.new_recovery_codes(db, user)
    audit.record(db, "account.recovery_codes_created", request=request, actor=user, target=user.email)
    _security_mail(db, user, "New recovery codes",
                   "New recovery codes were made for your account. The old ones no longer work.")
    db.commit()
    return _codes_page(request, codes, first=False)


@router.post("/account/2fa/disable", response_class=HTMLResponse)
def disable(request: Request, password: str = Form(""), code: str = Form(""), user: User = WebUser,
            db: Session = SessionDep):
    if not two_factor.is_on(user):
        return _redirect(HOME)
    if owned := workspace_rules.owned_requiring_two_factor(db, user):  # the owner would shut themselves out
        names = ", ".join(w.name for w in owned)
        return _account(request, db, user, tf_error=f"You own {names}, which requires two-factor sign-in. Turn "
                        "the rule off there first, or hand the workspace to another owner.")
    if not auth.verify_password(user, password):
        return _account(request, db, user, tf_error="Your password is not right.")
    if error := _code_ok(request, db, user, code):
        return _account(request, db, user, tf_error=error)
    two_factor.turn_off(db, user)
    audit.record(db, "account.2fa_disabled", request=request, actor=user, target=user.email)
    _security_mail(db, user, "Two-factor sign-in is off",
                   "Two-factor sign-in was turned off for your account. Logging in now needs only your password.")
    db.commit()
    return _redirect(HOME, "Two-factor sign-in is off.")

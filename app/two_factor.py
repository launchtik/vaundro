"""Two-factor sign-in: a 6-digit code from an authenticator app (TOTP, RFC 6238) after the password.

- The app's secret is stored encrypted with a key derived from SECRET_KEY (app/ai/keys.py), so 2FA
  needs SECRET_KEY. Rotating SECRET_KEY makes the secrets unreadable: people then sign in with a
  recovery code, or the server's admin turns 2FA off for them with ``vaundro reset-2fa EMAIL``.
- Codes: SHA-1, 6 digits, 30-second steps, one step of clock drift either way. A code works once:
  the step it matched is saved and earlier or equal steps are refused afterwards.
- Recovery codes: 10 at a time, each works once. Only a SHA-256 hash (salted with the account id)
  is kept. Making new ones cancels the old ones.
- Log-in: after the right password, an account with 2FA gets a login challenge (a random cookie,
  only its SHA-256 is stored) that lives 10 minutes and takes 5 wrong codes before it ends. A
  per-account throttle (10 wrong codes in 15 minutes) stops guessing across new challenges.
- API tokens and the MCP server keep working with their tokens alone: a token is its own secret,
  shown once; revoke it on the account page if it leaks. Turning 2FA on (and a password reset) revokes the
  tokens made before, which only needed the password.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
import uuid
from datetime import timedelta
from urllib.parse import quote

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app import auth
from app.ai import keys
from app.config import get_settings
from app.models import LoginChallenge, RecoveryCode, User

PURPOSE = b"vaundro-2fa:"
STEP = 30
DIGITS = 6
DRIFT = 1  # steps either side
RECOVERY_COUNT = 10
RECOVERY_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"  # no 0/o, 1/l/i
RECOVERY_LEN = 10
CHALLENGE_COOKIE = "vaundro_2fa"
CHALLENGE_PATH = "/login"
CHALLENGE_MINUTES = 10
CHALLENGE_ATTEMPTS = 5

code_throttle = auth.LoginThrottle(limit=10, window=15 * 60)


class TwoFactorError(ValueError):
    pass


# --- TOTP ------------------------------------------------------------------------------------

def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_for(secret: str, step: int) -> str:
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = digest[-1] & 0x0F
    n = (struct.unpack(">I", digest[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return str(n).zfill(DIGITS)


def current_step(t: float | None = None) -> int:
    return int((time.time() if t is None else t) // STEP)


def matching_step(secret: str, code: str, after: int | None = None, t: float | None = None) -> int | None:
    """The time step this code belongs to (within the allowed drift), if it is right and newer than ``after``."""
    code = "".join(c for c in (code or "") if c.isdigit())
    if len(code) != DIGITS:
        return None
    now = current_step(t)
    found = None
    for step in range(now - DRIFT, now + DRIFT + 1):  # check every step, so timing doesn't show which matched
        if hmac.compare_digest(code_for(secret, step), code) and (after is None or step > after):
            found = step
    return found


def otpauth_uri(secret: str, account: str) -> str:
    issuer = get_settings().app_name
    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP}")


def qr_svg(text: str) -> str:
    import segno  # pure Python, only needed on the setup page
    return segno.make(text, error="m").svg_inline(scale=4, border=3, dark="#111", light="#fff", omitsize=True,
                                                  title="QR code for your authenticator app")


def grouped(secret: str) -> str:
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


# --- account state ---------------------------------------------------------------------------------

def is_on(user: User) -> bool:
    return user.totp_enabled_at is not None


def can_set_up() -> bool:
    return keys.available()


def _secret(user: User) -> str:
    return keys.decrypt_secret(user.totp_secret, PURPOSE)


def begin_setup(user: User) -> str:
    """A new secret for an account that hasn't turned 2FA on yet (replaces an unfinished setup)."""
    if is_on(user):
        raise TwoFactorError("Two-factor sign-in is already on.")
    if not can_set_up():
        raise TwoFactorError("Two-factor sign-in needs SECRET_KEY set on the server. Ask whoever runs it.")
    secret = new_secret()
    user.totp_secret = keys.encrypt_secret(secret, PURPOSE)
    return secret


def pending_secret(user: User) -> str | None:
    if is_on(user) or not user.totp_secret:
        return None
    try:
        return _secret(user)
    except keys.KeyStoreError:
        return None


def finish_setup(db: Session, user: User, code: str) -> list[str]:
    """Turn 2FA on if ``code`` comes from the new secret. Returns the recovery codes (shown once)."""
    secret = pending_secret(user)
    if secret is None:
        raise TwoFactorError("Start the setup again.")
    step = matching_step(secret, code)
    if step is None:
        raise TwoFactorError("That code isn't right. Check the time on your phone is set automatically, and "
                             "type the code that shows now.")
    user.totp_enabled_at, user.totp_last_step = auth.now(), step
    return new_recovery_codes(db, user)


def turn_off(db: Session, user: User) -> None:
    user.totp_secret = user.totp_enabled_at = user.totp_last_step = None
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    db.execute(delete(LoginChallenge).where(LoginChallenge.user_id == user.id))


# --- recovery codes ---------------------------------------------------------------------------------

def _recovery_hash(user_id: uuid.UUID, code: str) -> str:
    return auth.sha256(f"{user_id}:{code}")


def _normal_recovery(code: str) -> str:
    return "".join(c for c in (code or "").lower() if c.isalnum())


def new_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = ["".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LEN)) for _ in range(RECOVERY_COUNT)]
    for c in codes:
        db.add(RecoveryCode(user_id=user.id, code_hash=_recovery_hash(user.id, c)))
    db.flush()
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def recovery_left(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(RecoveryCode).where(
        RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))) or 0


def check(db: Session, user: User, code: str) -> str | None:
    """'app' or 'recovery' if ``code`` is a right, unused code for this account (using it up), else None."""
    if not is_on(user):
        return None
    digits = "".join(c for c in (code or "") if c.isdigit())
    if len(digits) == DIGITS and len(_normal_recovery(code)) == DIGITS:
        try:
            secret = _secret(user)
        except keys.KeyStoreError:
            return None
        step = matching_step(secret, digits, after=user.totp_last_step)
        if step is None:
            return None
        # Claimed in the database, so the same code can't be used twice by two requests at once.
        claimed = db.execute(update(User).where(User.id == user.id, (User.totp_last_step.is_(None))
                                                | (User.totp_last_step < step)).values(totp_last_step=step))
        if claimed.rowcount != 1:
            return None
        user.totp_last_step = step
        return "app"
    rc = _normal_recovery(code)
    if len(rc) != RECOVERY_LEN:
        return None
    used = db.execute(update(RecoveryCode).where(
        RecoveryCode.user_id == user.id, RecoveryCode.code_hash == _recovery_hash(user.id, rc),
        RecoveryCode.used_at.is_(None)).values(used_at=auth.now()))
    return "recovery" if used.rowcount == 1 else None


# --- log-in challenges ------------------------------------------------------------------------------

def start_challenge(db: Session, user: User, next_url: str, user_agent: str | None) -> str:
    t = auth.now()
    db.execute(delete(LoginChallenge).where(LoginChallenge.expires_at <= t))
    raw = secrets.token_urlsafe(32)
    db.add(LoginChallenge(token_hash=auth.sha256(raw), user_id=user.id, next=next_url or None,
                          user_agent=(user_agent or "")[:300] or None, created_at=t,
                          expires_at=t + timedelta(minutes=CHALLENGE_MINUTES)))
    db.flush()
    return raw


def find_challenge(db: Session, raw: str | None) -> tuple[LoginChallenge, User] | None:
    if not raw or len(raw) > 200:
        return None
    ch = db.get(LoginChallenge, auth.sha256(raw))
    if ch is None or ch.expires_at <= auth.now() or ch.attempts >= CHALLENGE_ATTEMPTS:
        return None
    user = db.get(User, ch.user_id)
    if user is None or not is_on(user):
        return None
    return ch, user


def set_challenge_cookie(response, request, raw: str) -> None:
    response.set_cookie(CHALLENGE_COOKIE, raw, max_age=CHALLENGE_MINUTES * 60, httponly=True, samesite="lax",
                        secure=auth._cookie_secure(request), path=CHALLENGE_PATH)


def clear_challenge_cookie(response) -> None:
    response.delete_cookie(CHALLENGE_COOKIE, path=CHALLENGE_PATH)

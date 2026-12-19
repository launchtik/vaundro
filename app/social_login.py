"""Sign-in with Google, Apple and GitHub: the provider side (pages in app/social_login_web.py).

Each provider is off until all of its settings are set (docs/configuration.md#sign-in-with-google-apple-and-github),
and all are off without SECRET_KEY or in demo mode. Accounts are found by the provider's own stable id
(``user_identities.subject``); an email address is only used to link a first sign-in to an existing account, and only
when the provider says the address is verified.

The flow is the authorization code flow with ``state`` and, where the provider takes them, a ``nonce`` and PKCE. The
state, nonce and verifier ride in an encrypted, short-lived cookie. ID tokens come straight from the provider's token
endpoint over TLS, so their claims are checked (issuer, audience, expiry, nonce) but not their signature (OpenID
Connect Core 3.1.3.7). Tests replace ``_sender``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from app.ai.keys import KeyStoreError, available, decrypt_secret, encrypt_secret
from app.config import get_settings

PROVIDERS = ("google", "apple", "github")  # the order the buttons show in
LABELS = {"google": "Google", "apple": "Apple", "github": "GitHub"}
STATE_COOKIE, STATE_PURPOSE = "vaundro_oauth", b"vaundro-sign-in-state:"
SIGNUP_COOKIE, SIGNUP_PURPOSE = "vaundro_oauth_signup", b"vaundro-sign-in-signup:"
CONFIRM_COOKIE, CONFIRM_PURPOSE = "vaundro_reconfirm", b"vaundro-sign-in-confirm:"
STATE_SECONDS = 10 * 60
CONFIRM_SECONDS = 10 * 60  # a provider sign-in stands in for the password on account pages for this long

GOOGLE_AUTH, GOOGLE_TOKEN = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
APPLE_AUTH, APPLE_TOKEN, APPLE_ISSUER = ("https://appleid.apple.com/auth/authorize", "https://appleid.apple.com/auth/token",
                                         "https://appleid.apple.com")
GITHUB_AUTH, GITHUB_TOKEN = "https://github.com/login/oauth/authorize", "https://github.com/login/oauth/access_token"
GITHUB_API = "https://api.github.com"


class SignInError(Exception):
    pass


@dataclass
class Profile:
    subject: str
    email: str | None
    email_verified: bool
    name: str | None


def _secret(value) -> str:
    return value.get_secret_value() if value is not None else ""


def configured(provider: str) -> bool:
    s = get_settings()
    if s.demo_mode or not available():
        return False
    if provider == "google":
        return bool(s.google_signin_client_id and _secret(s.google_signin_client_secret))
    if provider == "apple":
        return bool(s.apple_signin_client_id and s.apple_signin_team_id and s.apple_signin_key_id
                    and _secret(s.apple_signin_private_key))
    if provider == "github":
        return bool(s.github_signin_client_id and _secret(s.github_signin_client_secret))
    return False


def enabled() -> list[str]:
    return [p for p in PROVIDERS if configured(p)]


def callback_url(provider: str, request_base: str) -> str:
    return (get_settings().base_url or request_base).rstrip("/") + f"/auth/{provider}/callback"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# --- the state cookie ------------------------------------------------------------------------

def start(provider: str, request_base: str, *, purpose: str = "login", next_url: str = "", invite: str = "",
          user_id: str = "") -> tuple[str, str]:
    """The provider's sign-in address and the value of the state cookie that goes with it."""
    s = get_settings()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    cb = callback_url(provider, request_base)
    if provider == "google":
        url = GOOGLE_AUTH + "?" + urllib.parse.urlencode({
            "client_id": s.google_signin_client_id, "redirect_uri": cb, "response_type": "code",
            "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge": challenge,
            "code_challenge_method": "S256", "prompt": "select_account"})
    elif provider == "apple":  # Apple posts the answer back (form_post) and takes no PKCE
        url = APPLE_AUTH + "?" + urllib.parse.urlencode({
            "client_id": s.apple_signin_client_id, "redirect_uri": cb, "response_type": "code",
            "response_mode": "form_post", "scope": "name email", "state": state, "nonce": nonce})
    else:
        url = GITHUB_AUTH + "?" + urllib.parse.urlencode({
            "client_id": s.github_signin_client_id, "redirect_uri": cb, "scope": "read:user user:email",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    cookie = encrypt_secret(json.dumps({"p": provider, "s": state, "n": nonce, "v": verifier, "purpose": purpose,
                                        "next": next_url, "invite": invite, "u": user_id,
                                        "e": int(time.time()) + STATE_SECONDS}), STATE_PURPOSE)
    return url, cookie


def read_state(cookie: str | None, provider: str, state: str) -> dict:
    """The state cookie's contents, if it is for this provider, matches ``state`` and hasn't expired."""
    try:
        d = json.loads(decrypt_secret(cookie or "", STATE_PURPOSE))
    except (KeyStoreError, ValueError):
        raise SignInError("That sign-in took too long or was started in another browser. Try again.")
    if d.get("p") != provider or not state or not secrets.compare_digest(str(d.get("s")), state) \
            or d.get("e", 0) < time.time():
        raise SignInError("That sign-in took too long or was started in another browser. Try again.")
    return d


def sealed(data: dict, purpose: bytes, seconds: int) -> str:
    return encrypt_secret(json.dumps({**data, "e": int(time.time()) + seconds}), purpose)


def unsealed(cookie: str | None, purpose: bytes) -> dict | None:
    if not cookie:
        return None
    try:
        d = json.loads(decrypt_secret(cookie, purpose))
    except (KeyStoreError, ValueError):
        return None
    return d if d.get("e", 0) >= time.time() else None


# --- talking to the providers -----------------------------------------------------------------

def _send(method: str, url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(1_000_001)
    except urllib.error.HTTPError as e:
        return e.code, e.read(100_000)
    except OSError as e:
        raise SignInError(f"Couldn't reach the sign-in service ({type(e).__name__}). Try again.")


def _sender():
    return _send


def _json(status: int, body: bytes, what: str):
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if status != 200 or data is None or (isinstance(data, dict) and data.get("error")):
        raise SignInError(f"{what} didn't accept the sign-in. Try again.")
    return data


def _post_form(url: str, fields: dict, what: str) -> dict:
    status, body = _sender()("POST", url, {"Content-Type": "application/x-www-form-urlencoded",
                                           "Accept": "application/json"}, urllib.parse.urlencode(fields).encode())
    return _json(status, body, what)


def _claims(id_token: str, issuers: tuple[str, ...], audience: str, nonce: str, what: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError, AttributeError):
        raise SignInError(f"{what} sent an answer that can't be read. Try again.")
    aud = claims.get("aud")
    if claims.get("iss") not in issuers or (aud != audience and not (isinstance(aud, list) and audience in aud)) \
            or float(claims.get("exp", 0)) < time.time() - 60 or claims.get("nonce") != nonce or not claims.get("sub"):
        raise SignInError(f"{what} sent an answer for another sign-in. Try again.")
    return claims


def _verified(value) -> bool:
    return value is True or value == "true"  # Apple sends the string "true"


def apple_client_secret() -> str:
    """The short-lived ES256 token Apple takes as the client secret, signed with the .p8 key."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    s = get_settings()
    pem = _secret(s.apple_signin_private_key).replace("\\n", "\n").strip().encode()
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except ValueError:
        raise SignInError("Sign-in with Apple isn't set up right on this server (APPLE_SIGNIN_PRIVATE_KEY).")
    now = int(time.time())
    head = _b64(json.dumps({"alg": "ES256", "kid": s.apple_signin_key_id}).encode())
    body = _b64(json.dumps({"iss": s.apple_signin_team_id, "iat": now, "exp": now + 300,
                            "aud": APPLE_ISSUER, "sub": s.apple_signin_client_id}).encode())
    r, s_ = decode_dss_signature(key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"{head}.{body}.{_b64(r.to_bytes(32, 'big') + s_.to_bytes(32, 'big'))}"


def finish(provider: str, code: str, st: dict, request_base: str, apple_user: str = "") -> Profile:
    """The code from the callback for the person's profile."""
    if not code:
        raise SignInError("The sign-in didn't finish. Try again.")
    s, cb = get_settings(), callback_url(provider, request_base)
    if provider == "google":
        tok = _post_form(GOOGLE_TOKEN, {"code": code, "client_id": s.google_signin_client_id,
                                        "client_secret": _secret(s.google_signin_client_secret), "redirect_uri": cb,
                                        "grant_type": "authorization_code", "code_verifier": st["v"]}, "Google")
        c = _claims(tok.get("id_token", ""), GOOGLE_ISSUERS, s.google_signin_client_id, st["n"], "Google")
        return Profile(str(c["sub"]), c.get("email"), _verified(c.get("email_verified")), c.get("name"))
    if provider == "apple":
        tok = _post_form(APPLE_TOKEN, {"code": code, "client_id": s.apple_signin_client_id,
                                       "client_secret": apple_client_secret(), "redirect_uri": cb,
                                       "grant_type": "authorization_code"}, "Apple")
        c = _claims(tok.get("id_token", ""), (APPLE_ISSUER,), s.apple_signin_client_id, st["n"], "Apple")
        name = None
        try:  # Apple sends the name once, on the first sign-in, beside the code
            n = (json.loads(apple_user) if apple_user else {}).get("name") or {}
            name = " ".join(x for x in (n.get("firstName"), n.get("lastName")) if isinstance(x, str) and x) or None
        except (ValueError, AttributeError):
            pass
        return Profile(str(c["sub"]), c.get("email"), _verified(c.get("email_verified")), name)
    tok = _post_form(GITHUB_TOKEN, {"code": code, "client_id": s.github_signin_client_id,
                                    "client_secret": _secret(s.github_signin_client_secret), "redirect_uri": cb,
                                    "code_verifier": st["v"]}, "GitHub")
    headers = {"Authorization": f"Bearer {tok.get('access_token', '')}", "Accept": "application/vnd.github+json",
               "User-Agent": "Vaundro"}
    me = _json(*_sender()("GET", GITHUB_API + "/user", headers), "GitHub")
    emails = _json(*_sender()("GET", GITHUB_API + "/user/emails", headers), "GitHub")
    primary = next((e for e in emails if isinstance(e, dict) and e.get("primary")), None) if isinstance(emails, list) else None
    if not isinstance(me, dict) or not me.get("id"):
        raise SignInError("GitHub sent an answer that can't be read. Try again.")
    return Profile(str(me["id"]), primary.get("email") if primary else None,
                   bool(primary and primary.get("verified") is True), me.get("name") or me.get("login"))

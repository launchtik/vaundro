"""One-line notices ("Saved.", "Not saved. ...") shown at the top of the next page after a redirect.

The notice travels in the address (``?msg=...``) so it survives the redirect without a cookie,
but it carries a signature (``&ms=...``) made with a key only this server knows. A page shows the
notice only when the signature matches, so a link made by someone else can't put their own words
on a Vaundro page under Vaundro's name. A notice with no signature, or a wrong one, is ignored.

The key comes from SECRET_KEY. Without it, a random key is made when the server starts: notices
still work, and only links to a notice made before a restart stop showing it.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from urllib.parse import quote

from starlette.requests import Request

from app.config import get_settings

_fallback_key = secrets.token_bytes(32)


def _key() -> bytes:
    secret = get_settings().secret_key
    base = secret.get_secret_value().encode() if secret else _fallback_key
    return hashlib.sha256(b"vaundro-flash\0" + base).digest()


def sign(msg: str) -> str:
    return hmac.new(_key(), msg.encode(), hashlib.sha256).hexdigest()[:32]


def query(msg: str) -> str:
    """The query string part (without ? or &) that makes the next page show this notice."""
    return f"msg={quote(msg)}&ms={sign(msg)}"


def read(request: Request) -> str | None:
    """The notice for this page, or None when there is none or its signature doesn't match."""
    msg = request.query_params.get("msg")
    sig = request.query_params.get("ms") or ""
    if not msg or not hmac.compare_digest(sig, sign(msg)):
        return None
    return msg


def undo_query(slug: str, entry_id) -> str:
    """With a delete's notice: the bin entry the next page offers to put back (an Undo button)."""
    value = f"{slug}/{entry_id}"
    return f"undo={quote(value)}&us={sign('undo:' + value)}"


def undo(request: Request) -> str | None:
    """The restore address for the notice's Undo button, or None. Signed, so a link can't offer another one."""
    value = request.query_params.get("undo") or ""
    if not value or not hmac.compare_digest(request.query_params.get("us") or "", sign("undo:" + value)):
        return None
    slug, _, entry = value.partition("/")
    return f"/w/{quote(slug)}/bin/{quote(entry)}/restore"


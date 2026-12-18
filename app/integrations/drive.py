"""Google Drive import (master plan step 71d): pick transcript files (docx, txt, vtt, Google Docs) in Drive and import
them into a project like an upload.

Off unless the server has a Google OAuth client (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET) and SECRET_KEY. Nothing is
stored in the database: the short-lived Google access token sits in an encrypted, HTTP-only cookie tied to the
person, for under an hour. Only Google's own hosts are called, and tests replace ``_sender``.
"""
from __future__ import annotations

import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from app.ai.keys import KeyStoreError, available, decrypt_secret, encrypt_secret
from app.config import get_settings

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
FILES = "https://www.googleapis.com/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.readonly"
CALLBACK = "/integrations/google/callback"
COOKIE, STATE_COOKIE = "vaundro_gdrive", "vaundro_gdrive_state"
PURPOSE = b"vaundro-google-drive:"
TOKEN_SECONDS = 50 * 60  # Google's access tokens last an hour
MAX_FILES = 20
GDOC = "application/vnd.google-apps.document"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
KINDS = {DOCX: ".docx", "text/plain": ".txt", "text/vtt": ".vtt", GDOC: ".docx"}


class DriveError(Exception):
    pass


def enabled() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and s.google_client_secret.get_secret_value()
                and available())


def redirect_uri(request_base: str) -> str:
    return (get_settings().base_url or request_base).rstrip("/") + CALLBACK


def new_state() -> str:
    return secrets.token_urlsafe(24)


def auth_url(state: str, request_base: str) -> str:
    return AUTH + "?" + urllib.parse.urlencode({
        "client_id": get_settings().google_client_id, "redirect_uri": redirect_uri(request_base),
        "response_type": "code", "scope": SCOPE, "state": state, "access_type": "online",
        "include_granted_scopes": "true", "prompt": "select_account"})


def _send(method: str, url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, e.read(100_000)
    except OSError as e:
        raise DriveError(f"Couldn't reach Google ({type(e).__name__}).")


MAX_BYTES = 5 * 1024 * 1024 + 1  # a bigger file is refused by the import (5 MB) anyway


def _sender():
    return _send


def exchange(code: str, request_base: str) -> str:
    """The authorization code for an access token."""
    s = get_settings()
    body = urllib.parse.urlencode({"code": code, "client_id": s.google_client_id,
                                   "client_secret": s.google_client_secret.get_secret_value(),
                                   "redirect_uri": redirect_uri(request_base), "grant_type": "authorization_code"})
    status, data = _sender()("POST", TOKEN, {"Content-Type": "application/x-www-form-urlencoded"}, body.encode())
    try:
        token = json.loads(data).get("access_token") if status == 200 else None
    except ValueError:
        token = None
    if not token:
        raise DriveError("Google didn't give access to Drive. Try again.")
    return token


def cookie_value(token: str, user_id) -> str:
    return encrypt_secret(json.dumps({"t": token, "u": user_id.hex, "e": int(time.time()) + TOKEN_SECONDS}), PURPOSE)


def token_from(cookie: str | None, user_id) -> str | None:
    """The access token in the cookie, if it is this person's and not expired."""
    if not cookie:
        return None
    try:
        d = json.loads(decrypt_secret(cookie, PURPOSE))
    except (KeyStoreError, ValueError):
        return None
    return d["t"] if d.get("u") == user_id.hex and d.get("e", 0) > time.time() else None


def _get(url: str, token: str) -> bytes:
    status, data = _sender()("GET", url, {"Authorization": f"Bearer {token}"})
    if status == 401:
        raise DriveError("Google access ran out. Connect Google Drive again.")
    if status != 200:
        raise DriveError(f"Google Drive answered {status}.")
    return data


def files(token: str, words: str = "") -> list[dict]:
    """Transcript-like files the person can open, newest first (50 at most)."""
    kinds = " or ".join(f"mimeType='{m}'" for m in KINDS)
    q = f"trashed=false and ({kinds} or name contains '.vtt')"
    if words.strip():
        q += " and name contains '" + words.strip()[:100].replace("\\", "\\\\").replace("'", "\\'") + "'"
    url = FILES + "?" + urllib.parse.urlencode({"q": q, "orderBy": "modifiedTime desc", "pageSize": 50,
                                                "fields": "files(id,name,mimeType,size,modifiedTime)",
                                                "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
    try:
        return json.loads(_get(url, token)).get("files", [])
    except ValueError:
        raise DriveError("Google Drive's answer couldn't be read.")


def _file_id(fid: str) -> str:
    if not fid or len(fid) > 200 or not all(c.isalnum() or c in "-_" for c in fid):
        raise DriveError("That isn't a Drive file.")
    return fid


def download(token: str, fid: str) -> tuple[str, bytes]:
    """A file's name (with an extension the importer reads) and bytes; Google Docs come as .docx."""
    fid = _file_id(fid)
    try:
        meta = json.loads(_get(f"{FILES}/{fid}?fields=name,mimeType&supportsAllDrives=true", token))
    except ValueError:
        raise DriveError("Google Drive's answer couldn't be read.")
    name, mime = str(meta.get("name") or "transcript"), meta.get("mimeType")
    if mime == GDOC:
        data = _get(f"{FILES}/{fid}/export?" + urllib.parse.urlencode({"mimeType": DOCX}), token)
    else:
        data = _get(f"{FILES}/{fid}?alt=media&supportsAllDrives=true", token)
    ext = KINDS.get(mime, ".vtt" if name.lower().endswith(".vtt") else "")
    if not ext:
        raise DriveError(f"{name} isn't a docx, txt or vtt file.")
    return (name if name.lower().endswith(ext) else name + ext), data

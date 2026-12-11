"""Encrypting workspace API keys at rest, and keeping keys out of messages and logs.

Keys are encrypted with Fernet using a key derived from SECRET_KEY. If
SECRET_KEY is not set, workspaces cannot save keys (the server-wide AI_API_KEY
still works). Rotating SECRET_KEY makes saved keys unreadable; workspaces then
have to enter their key again.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class KeyStoreError(Exception):
    pass


def _fernet() -> Fernet:
    secret = get_settings().secret_key
    if secret is None or not secret.get_secret_value():
        raise KeyStoreError("Set SECRET_KEY on the server before saving an API key in a workspace.")
    digest = hashlib.sha256(b"vaundro-ai-key:" + secret.get_secret_value().encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_key(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_key(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise KeyStoreError("The saved API key cannot be read (SECRET_KEY changed?). Enter the key again.")


def key_hint(plain: str) -> str:
    return "…" + plain[-4:] if len(plain) >= 8 else "…"


def redact(text: str, *secrets: str | None) -> str:
    """Remove secrets from a message before it is shown or logged."""
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "[redacted]")
    return text

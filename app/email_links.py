"""One-time links sent by email (app/mail.py): password resets and the sign-up address check.

The link holds a random token; only its SHA-256 is stored (email_links), like session and API tokens.
A link works once, until it expires, and only while the account still has the address it was sent to.
Asking for a new link of the same kind makes the older ones stop working.
"""
import secrets
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app import auth
from app.models import EmailLink, User

LIFETIME = {"reset": timedelta(hours=1), "confirm": timedelta(days=3)}


def create(db: Session, user: User, purpose: str) -> str:
    """A new link token for ``user`` (the raw value goes in the email, never into the database)."""
    t = auth.now()
    db.execute(update(EmailLink).where(EmailLink.user_id == user.id, EmailLink.purpose == purpose,
                                       EmailLink.used_at.is_(None)).values(used_at=t))
    raw = secrets.token_urlsafe(32)
    db.add(EmailLink(token_hash=auth.sha256(raw), user_id=user.id, purpose=purpose, email=user.email,
                     created_at=t, expires_at=t + LIFETIME[purpose]))
    db.flush()
    return raw


def find(db: Session, raw: str, purpose: str) -> tuple[EmailLink, User] | None:
    """The unused, unexpired link and its account, or None. Doesn't use it up."""
    if not raw or len(raw) > 200:
        return None
    link = db.get(EmailLink, auth.sha256(raw))
    if link is None or link.purpose != purpose or link.used_at is not None or link.expires_at <= auth.now():
        return None
    user = db.get(User, link.user_id)
    if user is None or user.email != link.email:
        return None
    return link, user


def use(db: Session, link: EmailLink) -> None:
    """Mark the link used, and any other open link of the same kind for that account."""
    db.execute(update(EmailLink).where(EmailLink.user_id == link.user_id, EmailLink.purpose == link.purpose,
                                       EmailLink.used_at.is_(None)).values(used_at=auth.now()))



def end_open(db: Session, user_id, purpose: str) -> None:
    """Stop every unused link of this kind for the account (a password changed another way ends reset links)."""
    db.execute(update(EmailLink).where(EmailLink.user_id == user_id, EmailLink.purpose == purpose,
                                       EmailLink.used_at.is_(None)).values(used_at=auth.now()))

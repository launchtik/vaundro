"""Terms at sign-up: the person ticks a box to agree to the terms, and the version they agreed to is
kept on their account (users.terms_version, users.terms_accepted_at) with an audit event.

On only when TERMS_URL and TERMS_VERSION are set, and never in demo mode. When TERMS_VERSION changes,
everyone agrees again the next time they open a page (/terms/accept). The API and MCP keep working
in between, so a terms update never breaks someone's integration.
"""
from sqlalchemy.orm import Session
from starlette.requests import Request

from app import audit
from app.config import get_settings
from app.models import User


def enabled() -> bool:
    s = get_settings()
    return bool(s.terms_url and s.terms_version) and not s.demo_mode


def version() -> str | None:
    return get_settings().terms_version if enabled() else None


def must_accept(user: User) -> bool:
    return enabled() and user.terms_version != get_settings().terms_version


def accept(db: Session, user: User, request: Request | None = None) -> None:
    from app.auth import now
    user.terms_version = get_settings().terms_version
    user.terms_accepted_at = now()
    audit.record(db, "account.terms_accepted", request=request, actor=user, target=user.email,
                 version=user.terms_version)


def links() -> dict:
    s = get_settings()
    return {"terms_on": enabled(), "terms_url": s.terms_url, "privacy_url": s.privacy_url}

"""Outgoing email over SMTP (docs/email.md): password resets, the sign-up address check and billing notices.

Off until SMTP_HOST is set (or MAIL_BACKEND=memory in tests). Mail is queued on the database session with
``queue`` and sent only once that session commits, so a rolled-back request never emails anyone. Sending
happens in a background thread: a slow or failing mail service never holds up a page. Failures are logged
without the address.

Every message is plain text, from MAIL_FROM. Nothing here is marketing: each message is about the
recipient's own account or workspace.
"""
import logging
import smtplib
import ssl
import threading
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.config import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    body: str


# MAIL_BACKEND=memory keeps messages here instead of sending them (tests).
outbox: list[Mail] = []


def enabled() -> bool:
    """Email is set up. Links in mail always use BASE_URL, never the request's Host header (which a
    visitor can set), so email stays off until BASE_URL is set too."""
    s = get_settings()
    if s.demo_mode or not s.base_url:
        return False
    return s.mail_backend == "memory" or bool(s.smtp_host)


def link(path: str) -> str:
    """An absolute link for an email: BASE_URL + path."""
    return get_settings().base_url.rstrip("/") + path


def check_signups() -> bool:
    """Do new accounts from open sign-up confirm their address first?"""
    s = get_settings()
    return enabled() and (s.email_check_signups if s.email_check_signups is not None else True)


def _sender() -> str:
    s = get_settings()
    if s.mail_from:
        return s.mail_from
    return formataddr((s.app_name, s.smtp_username or "no-reply@localhost"))


def build(mail: Mail) -> EmailMessage:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = _sender()
    msg["To"] = mail.to
    msg["Subject"] = mail.subject
    if s.mail_reply_to:
        msg["Reply-To"] = s.mail_reply_to
    msg["Message-ID"] = make_msgid(domain=_sender().rpartition("@")[2].strip("> ") or None)
    msg["Auto-Submitted"] = "auto-generated"  # RFC 3834: no out-of-office replies to these
    msg.set_content(mail.body)
    return msg


def deliver(mail: Mail) -> bool:
    """Send one message now. Returns False (and logs, without the address) if it couldn't be sent."""
    s = get_settings()
    if s.mail_backend == "memory":
        outbox.append(mail)
        return True
    if not s.smtp_host:
        return False
    msg = build(mail)
    try:
        context = ssl.create_default_context()
        if s.smtp_security == "ssl":
            conn = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=30, context=context)
        else:
            conn = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30)
        with conn:
            if s.smtp_security == "starttls":
                conn.starttls(context=context)
            if s.smtp_username:
                conn.login(s.smtp_username, s.smtp_password.get_secret_value() if s.smtp_password else "")
            conn.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException) as e:
        log.warning("Could not send the email %r: %s", mail.subject, e)
        return False


def _send_later(mails: list[Mail]) -> None:
    if get_settings().mail_backend == "memory":
        for m in mails:
            deliver(m)
        return
    threading.Thread(target=lambda: [deliver(m) for m in mails], name="mail", daemon=True).start()


def queue(db: Session, to: str, subject: str, body: str) -> None:
    """Send this message once ``db`` commits (nothing is sent if it rolls back). No-op when email is off."""
    if not enabled() or not to:
        return
    if not db.in_transaction():
        db.begin()  # so a rollback before any query still drops the message
    db.info.setdefault("mail_queue", []).append(Mail(to, subject, body))


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    mails = session.info.pop("mail_queue", None)
    if mails:
        _send_later(mails)


@event.listens_for(Session, "after_soft_rollback")
def _after_rollback(session: Session, previous_transaction) -> None:
    if not session.in_transaction():  # the whole transaction, not a savepoint inside it
        session.info.pop("mail_queue", None)

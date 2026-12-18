"""Outgoing email (docs/email.md): password resets, the sign-up address check, billing notices and alerts.

Sent over SMTP, or with MAIL_BACKEND=resend through Resend's HTTPS API (for hosts that block SMTP, such as
Railway's Trial and Hobby plans). Off until SMTP_HOST is set, or the Resend key and MAIL_FROM with
MAIL_BACKEND=resend (or MAIL_BACKEND=memory in tests). Mail is queued on the database session with
``queue`` and sent only once that session commits, so a rolled-back request never emails anyone. Sending
happens in a background thread: a slow or failing mail service never holds up a page. Failures are logged
without the address.

Every message is plain text, from MAIL_FROM. Nothing here is marketing: each message is about the
recipient's own account or workspace. Mention and reply emails and the weekly digest (app/notify_email.py,
app/digest.py) carry List-Unsubscribe headers and a link that stops them; nothing else can be turned off because
nothing else is optional.
"""
import json
import logging
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.request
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
    headers: tuple[tuple[str, str], ...] = ()  # extra headers, such as List-Unsubscribe


# MAIL_BACKEND=memory keeps messages here instead of sending them (tests).
outbox: list[Mail] = []


RESEND_URL = "https://api.resend.com/emails"


def _resend_key(s) -> str | None:
    key = s.resend_api_key or s.smtp_password
    return key.get_secret_value() if key else None


def can_send(settings=None) -> bool:
    """A way to send mail is set up (alerts need only this; links in mail also need BASE_URL)."""
    s = settings or get_settings()
    if s.mail_backend == "memory":
        return True
    if s.mail_backend == "resend":
        return bool(_resend_key(s) and s.mail_from)
    return bool(s.smtp_host)


def enabled() -> bool:
    """Email is set up. Links in mail always use BASE_URL, never the request's Host header (which a
    visitor can set), so email stays off until BASE_URL is set too."""
    s = get_settings()
    if s.demo_mode or not s.base_url:
        return False
    return can_send(s)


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
    for k, v in mail.headers:
        msg[k] = v
    msg.set_content(mail.body)
    return msg


def allowed(to: str, settings=None) -> bool:
    """May this address get email? MAIL_ONLY_TO limits it; on a staging copy, unset means nobody."""
    if to.strip().lower().endswith(".invalid"):  # service accounts' made-up addresses (app/service_accounts.py)
        return False
    s = settings or get_settings()
    only = [x.strip().lower() for x in s.mail_only_to.split(",") if x.strip()]
    if not only:
        return not s.staging
    to = to.strip().lower()
    domain = "@" + to.rpartition("@")[2]
    return any(to == x or (x.startswith("@") and domain == x) for x in only)


def count(column: str, n: int = 1) -> None:
    """Add to this hour's email counts (``mail_counts``: sent, failed, bounced, complained), which the alerts
    and /ops read. Counts only, never an address. Never raises: counting must not stop an email."""
    if column not in ("sent", "failed", "bounced", "complained"):
        raise ValueError(column)
    try:
        from sqlalchemy import text as sql
        from app.db import engine
        with engine.begin() as conn:
            conn.execute(sql(f"INSERT INTO mail_counts (hour, {column}) VALUES (date_trunc('hour', now()), :n) "
                             f"ON CONFLICT (hour) DO UPDATE SET {column} = mail_counts.{column} + :n"), {"n": n})
    except Exception:  # noqa: BLE001 - a missing table (old schema) or a database hiccup
        log.warning("Could not count an email in mail_counts", exc_info=True)


def deliver(mail: Mail) -> bool:
    """Send one message now. Returns False (and logs, without the address) if it couldn't be sent. Each
    attempt that isn't held back by MAIL_ONLY_TO is counted as sent or failed (``count``)."""
    s = get_settings()
    if not allowed(mail.to, s):
        log.info("Held the email %r: its recipient is not in MAIL_ONLY_TO", mail.subject)
        return True  # held on purpose, not a failure: nothing retries it
    ok = _deliver(mail, s)
    count("sent" if ok else "failed")
    return ok


# shortcut: retries live in the sending thread, so a restart still drops what is waiting; a mail outbox table
# drained like webhook_deliveries would survive that, if lost digests ever show up in mail_counts.
RETRY_AFTER = (2, 15)  # seconds before trying again after a busy (429) or briefly unreachable mail service


def _deliver(mail: Mail, s) -> bool:
    for wait in (*RETRY_AFTER, None):
        ok = _attempt(mail, s)
        if ok is not None:
            return ok
        if wait is None:
            return False
        time.sleep(wait)
    return False


def _attempt(mail: Mail, s) -> bool | None:
    """True if sent, False if it can't be, None if it may go through on another try."""
    if s.mail_backend == "memory":
        outbox.append(mail)
        return True
    if s.mail_backend == "resend":
        return _deliver_resend(mail)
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
        hint = ""
        if isinstance(e, OSError) and not isinstance(e, smtplib.SMTPException):
            hint = (" (some hosts block SMTP, such as Railway's Trial and Hobby plans; with Resend, "
                    "set MAIL_BACKEND=resend to send over HTTPS instead)")
        log.warning("Could not send the email %r: %s%s", mail.subject, e, hint)
        if isinstance(e, smtplib.SMTPResponseException):
            return None if 400 <= e.smtp_code < 500 else False  # 4xx: try again later, as SMTP says
        # couldn't connect, or the connection dropped: worth another try; anything else (refused recipient) isn't
        return None if isinstance(e, smtplib.SMTPServerDisconnected) or not isinstance(e, smtplib.SMTPException) \
            else False


def _deliver_resend(mail: Mail) -> bool:
    """Send through Resend's HTTPS API (https://resend.com/docs/api-reference/emails/send-email)."""
    s = get_settings()
    key = _resend_key(s)
    if not key or not s.mail_from:
        log.warning("Could not send the email %r: MAIL_BACKEND=resend needs RESEND_API_KEY and MAIL_FROM",
                    mail.subject)
        return False
    payload = {"from": s.mail_from, "to": [mail.to], "subject": mail.subject, "text": mail.body,
               "headers": {"Auto-Submitted": "auto-generated", **dict(mail.headers)}}
    if s.mail_reply_to:
        payload["reply_to"] = s.mail_reply_to
    req = urllib.request.Request(RESEND_URL, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                          "User-Agent": "vaundro"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
        return True
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read(2000) or b"{}").get("message") or ""
        except ValueError:
            why = ""
        log.warning("Could not send the email %r: Resend answered %s %s", mail.subject, e.code,
                    why.replace(mail.to, "[recipient]")[:300])
        return None if e.code == 429 or e.code >= 500 else False
    except (urllib.error.URLError, OSError) as e:
        log.warning("Could not send the email %r: could not reach Resend (%s)", mail.subject,
                    getattr(e, "reason", e))
        return None


def _send_later(mails: list[Mail]) -> None:
    if get_settings().mail_backend == "memory":
        for m in mails:
            deliver(m)
        return
    threading.Thread(target=lambda: [deliver(m) for m in mails], name="mail", daemon=True).start()


def queue(db: Session, to: str, subject: str, body: str, headers: dict[str, str] | None = None) -> None:
    """Send this message once ``db`` commits (nothing is sent if it rolls back). No-op when email is off."""
    if not enabled() or not to:
        return
    if not db.in_transaction():
        db.begin()  # so a rollback before any query still drops the message
    db.info.setdefault("mail_queue", []).append(Mail(to, subject, body, tuple((headers or {}).items())))


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    mails = session.info.pop("mail_queue", None)
    if mails:
        _send_later(mails)


@event.listens_for(Session, "after_soft_rollback")
def _after_rollback(session: Session, previous_transaction) -> None:
    if not session.in_transaction():  # the whole transaction, not a savepoint inside it
        session.info.pop("mail_queue", None)

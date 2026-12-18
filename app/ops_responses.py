"""Automatic ops responses (master plan step 31, docs/alerts.md#automatic-responses).

What the server does by itself before it emails the operator, and the extra checks ``app.alerts`` runs:

- **Recordings.** A transcription that stops (no heartbeat) or crashes with an error that isn't about the file is
  put back in the queue once, recording and all (app/transcription/jobs.py). Only when the second try fails too
  is it marked ``server_fault`` and failed; ``transcription_failures`` turns those into an alert. Recordings
  queued for over an hour while a worker runs are an alert too (the queue is stuck, not empty).
- **Email.** Every send is counted by the hour in ``mail_counts`` (app/mail.py). Sends that fail are an alert
  (``ALERT_EMAIL_FAILURES`` in an hour); so are bounces and spam reports above the rates at which Resend starts
  to limit an account, counted from Resend's webhook (``/hooks/resend``, signed with RESEND_WEBHOOK_SECRET).
- **Support replies.** A support request whose reply is due within ALERT_SUPPORT_HOURS emails the operators once
  (``remind_support``); one past its deadline is an alert (``late_support``).
- **Cost spikes.** The last 24 hours of transcription (the one thing a hosted server pays for per use: CPU time)
  and email (Resend's plan has a monthly allowance) against the daily average of the 7 days before.

Alerts say what and how many, never whose: no addresses, names or interview content.
"""
from __future__ import annotations

import json
import logging
from datetime import timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import mail
from app.billing import polar
from app.config import Settings, get_settings

log = logging.getLogger("vaundro.ops")

router = APIRouter()
RESEND_WEBHOOK_PATH = "/hooks/resend"

# Resend reviews an account above about 4% bounces or 0.08% spam reports; warn before that, once there is
# enough mail for a rate to mean something.
BOUNCE_RATE = 0.03
COMPLAINT_RATE = 0.001
RATE_MIN_SENT = 30

# --- checks -----------------------------------------------------------------------------------------------------

def problems(db: Session, settings: Settings) -> list[tuple[str, str, str]]:
    """(key, title, detail) for each automatic-response problem found now."""
    out = []
    out += transcription_failures(db, settings)
    out += email_problems(db, settings)
    out += cost_spikes(db, settings)
    out += late_support(db, settings)
    return out


def late_support(db: Session, settings: Settings) -> list[tuple[str, str, str]]:
    """Support requests past their reply deadline (app/support.py): how many, never whose or what about."""
    from app import support
    late = support.overdue(db)
    if not late:
        return []
    return [("support_late", f"{len(late)} support request(s) past their reply time",
             f"{len(late)} support request(s) haven't had an answer by their deadline. "
             "Answer them at /ops/support.")]


def remind_support(db: Session, settings: Settings) -> int:
    """Email the operators once per deadline when a support request's reply is due within ALERT_SUPPORT_HOURS.
    The request's number, subject, deadline and a link: never the customer's words or address. Goes to
    OPERATOR_EMAILS, or ALERT_EMAIL when none are set. Returns how many reminders were sent."""
    from app import ops, support
    if settings.alert_support_hours <= 0 or not mail.enabled():
        return 0
    to = sorted(ops.operator_emails(settings)) or [settings.alert_email]
    to = [a for a in to if a]
    sent = 0
    for t in support.due_within(db, settings.alert_support_hours):
        if t.reminded_at is not None or not support.mark_reminded(db, t):
            continue
        db.commit()  # claim it first, so a crash or a second container never sends it twice
        left = t.reply_due_at - support.now()
        hours, minutes = divmod(max(0, int(left.total_seconds() // 60)), 60)
        left_s = f"{hours} h {minutes} min" if hours else f"{minutes} min"
        due = t.reply_due_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        body = (f"Support request #{t.number} needs a reply within {left_s} (by {due}):\n"
                f"\"{t.subject}\"" + (" · priority support" if t.priority else "") + "\n\n"
                f"Answer it on the operator dashboard:\n{mail.link(f'/ops/support/{t.number}')}\n\n"
                "One reminder per deadline. If it passes, the alerts email ALERT_EMAIL that requests are late.\n")
        for a in to:
            mail.deliver(mail.Mail(a, f"[{settings.app_name} support] Reply due in {left_s}: #{t.number}", body))
        sent += 1
    return sent


def transcription_failures(db: Session, settings: Settings) -> list[tuple[str, str, str]]:
    out = []
    failed = db.scalar(text("SELECT count(*) FROM transcription_jobs WHERE status = 'failed' AND server_fault "
                            "AND finished_at > now() - interval '1 hour'"))
    if failed:
        retried = db.scalar(text("SELECT count(*) FROM transcription_jobs WHERE retried_at > now() - interval '1 hour'"))
        out.append(("transcription_failed", f"{failed} recording(s) failed to transcribe after a retry",
                    f"In the last hour {failed} recording(s) failed because of the server, after being tried again "
                    f"({retried} retr{'y' if retried == 1 else 'ies'} in all). The people who uploaded them see the "
                    "failure and can upload again. The reason is in the transcription worker's logs "
                    "(docs/transcription.md)."))
    if settings.transcribe == "worker":
        stuck = db.scalar(text("SELECT count(*) FROM transcription_jobs WHERE status = 'queued' "
                               "AND created_at < now() - interval '1 hour'"))
        alive = db.scalar(text("SELECT count(*) FROM transcription_workers "
                               "WHERE seen_at > now() - interval '5 minutes'"))
        if stuck and alive:
            out.append(("transcription_queue_stuck", f"{stuck} recording(s) waiting over an hour",
                        f"A worker is running, but {stuck} recording(s) have been queued for more than an hour. "
                        "It may be busy with long recordings, or stuck. Look at the worker's logs; restarting it "
                        "puts a stuck recording back in the queue."))
    return out


def _mail_totals(db: Session, since: str) -> dict:
    row = db.execute(text("SELECT coalesce(sum(sent), 0) AS sent, coalesce(sum(failed), 0) AS failed, "
                          "coalesce(sum(bounced), 0) AS bounced, coalesce(sum(complained), 0) AS complained "
                          f"FROM mail_counts WHERE hour > now() - interval '{since}'")).mappings().one()
    return dict(row)


def email_problems(db: Session, settings: Settings) -> list[tuple[str, str, str]]:
    out = []
    # date_trunc puts this hour's sends at the start of the hour, so "the last hour" reads the current and the
    # previous hour bucket.
    hour = _mail_totals(db, "2 hours")
    if hour["failed"] >= max(1, settings.alert_email_failures):
        out.append(("email_failing", f"{hour['failed']} email(s) could not be sent",
                    f"In the last hour or two, {hour['failed']} email(s) failed and {hour['sent']} went out. "
                    "Password resets, sign-up checks and billing notices may not be arriving. The reason is in the "
                    "app's logs (search for \"Could not send the email\"); check the Resend or SMTP settings "
                    "(docs/email.md). This alert may not reach you while sending is broken: /ops shows it too."))
    day = _mail_totals(db, "24 hours")
    sent = day["sent"]
    if sent >= RATE_MIN_SENT and day["bounced"] / sent >= BOUNCE_RATE:
        out.append(("email_bounces", f"{day['bounced']} of {sent} emails bounced in a day",
                    f"That is {day['bounced'] / sent:.1%}. Resend reviews accounts at about 4%, and may pause sending. "
                    "Look at the bounced addresses in Resend's dashboard (Emails, filter Bounced)."))
    if sent >= RATE_MIN_SENT and day["complained"] / sent >= COMPLAINT_RATE:
        out.append(("email_complaints", f"{day['complained']} email(s) marked as spam in a day",
                    f"{day['complained']} of {sent} emails were reported as spam. Resend reviews accounts at about "
                    "0.08%. Look at which emails in Resend's dashboard (Emails, filter Complained)."))
    elif day["complained"] and sent < RATE_MIN_SENT:
        out.append(("email_complaints", f"{day['complained']} email(s) marked as spam in a day",
                    "Someone reported a Vaundro email as spam. Look at which one in Resend's dashboard (Emails, "
                    "filter Complained)."))
    return out


def _spike(today: float, week: float, factor: float, floor: float) -> bool:
    return today >= floor and today >= factor * week / 7


def cost_spikes(db: Session, settings: Settings) -> list[tuple[str, str, str]]:
    out = []
    factor = max(1.5, settings.alert_spike_factor)
    secs = db.execute(text(
        "SELECT coalesce(sum(seconds) FILTER (WHERE recorded_at > now() - interval '1 day'), 0), "
        "coalesce(sum(seconds) FILTER (WHERE recorded_at <= now() - interval '1 day'), 0) "
        "FROM transcription_usage WHERE recorded_at > now() - interval '8 days'")).one()
    today_h, week_h = secs[0] / 3600, secs[1] / 3600
    if _spike(today_h, week_h, factor, settings.alert_spike_min_hours):
        top = db.execute(text(
            "SELECT count(DISTINCT workspace_id), max(s) FROM (SELECT workspace_id, sum(seconds) / 3600 AS s "
            "FROM transcription_usage WHERE recorded_at > now() - interval '1 day' GROUP BY workspace_id) x")).one()
        out.append(("spike_transcription", f"{today_h:.1f} hours transcribed in a day (usually {week_h / 7:.1f})",
                    f"The last 24 hours used {today_h:.1f} hours of transcription against a daily average of "
                    f"{week_h / 7:.1f} over the week before, across {top[0]} workspace(s); the busiest used "
                    f"{(top[1] or 0):.1f} hours. Plans cap each workspace's hours, so this is server time, not a "
                    "bill: look at the worker's CPU use on your host and the workspaces on /ops."))
    row = db.execute(text(
        "SELECT coalesce(sum(sent) FILTER (WHERE hour > now() - interval '1 day'), 0), "
        "coalesce(sum(sent) FILTER (WHERE hour <= now() - interval '1 day'), 0) "
        "FROM mail_counts WHERE hour > now() - interval '8 days'")).one()
    if _spike(row[0], row[1], factor, settings.alert_spike_min_emails):
        out.append(("spike_email", f"{row[0]} emails sent in a day (usually {row[1] / 7:.0f})",
                    f"The last 24 hours sent {row[0]} emails against a daily average of {row[1] / 7:.0f} over the week "
                    "before. Resend's plans have daily and monthly limits; a loop or a flood of sign-ups can use "
                    "them up. Look at Resend's dashboard to see which emails."))
    return out


def summary(db: Session) -> dict:
    """Numbers for /ops: email in the last 24 hours, recordings retried and failed by the server in 7 days."""
    try:
        day = _mail_totals(db, "24 hours")
        tr = db.execute(text(
            "SELECT count(*) FILTER (WHERE retried_at > now() - interval '7 days'), "
            "count(*) FILTER (WHERE status = 'failed' AND server_fault AND finished_at > now() - interval '7 days') "
            "FROM transcription_jobs")).one()
    except Exception:  # noqa: BLE001 - /ops must open even on an older schema
        db.rollback()
        return {}
    return {**day, "retried": tr[0], "server_failed": tr[1]}


# --- Resend webhook --------------------------------------------------------------------------------------------

COUNTED = {"email.bounced": "bounced", "email.complained": "complained", "email.failed": "failed"}


def verify_resend(body: bytes, headers, secret: str) -> None:
    """Resend signs webhooks with Svix, the same scheme as Standard Webhooks under ``svix-*`` header names."""
    mapped = {"webhook-id": headers.get("svix-id") or headers.get("webhook-id"),
              "webhook-timestamp": headers.get("svix-timestamp") or headers.get("webhook-timestamp"),
              "webhook-signature": headers.get("svix-signature") or headers.get("webhook-signature")}
    polar.verify(body, mapped, secret)


@router.post(RESEND_WEBHOOK_PATH)
async def resend_webhook(request: Request):
    """Counts bounces, spam reports and failed deliveries from Resend. Reads only the event type: the address and
    subject in the event are never stored or logged."""
    secret = get_settings().resend_webhook_secret
    if secret is None:
        return JSONResponse({"detail": "not found"}, status_code=404)
    body = await request.body()
    try:
        verify_resend(body, request.headers, secret.get_secret_value())
    except polar.WebhookError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    try:
        kind = json.loads(body or b"{}").get("type")
    except (ValueError, AttributeError):
        return JSONResponse({"detail": "not JSON"}, status_code=400)
    column = COUNTED.get(kind)
    if column:
        mail.count(column)
        log.info("Resend reported %s", kind)
    return {"ok": True}

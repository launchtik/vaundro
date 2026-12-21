"""Email the operator when something breaks: the site is down, server errors pile up, the nightly copy
or the Railway audit copy stops, recordings wait with no transcription worker, and the automatic-response
checks in app/ops_responses.py (recordings that failed after a retry, email that fails or bounces, cost spikes).

Off unless ALERT_EMAIL is set and email can be sent (docs/alerts.md). Every ALERT_CHECK_MINUTES, one container
(a Postgres advisory lock picks it) runs the checks. A new problem sends one email; it is repeated every
ALERT_REPEAT_HOURS while it lasts, and a short "resolved" email follows when it clears. What was sent is
kept in ``alert_state`` so a restart or a second container doesn't send it again.

Alerts never hold interview content, people's names or addresses: only what failed, where (a route
pattern such as ``/p/{slug}``, never the address with its ids or tokens) and how many times.

Run on the transcription worker with ALERT_WATCH_URL pointing at the web app's /healthz, so the two
services watch each other. A watch from inside Railway can't see Railway itself going down: pair it with
an outside uptime monitor (docs/alerts.md).
"""
import json
import logging
import threading
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import mail
from app.config import Settings, get_settings
from app.db import SessionLocal, engine

log = logging.getLogger("vaundro.alerts")

LOCK_KEY = 7_202_614
ERROR_KEY = "server_errors"
EVENT_KEYS = {"transcription_failed"}  # like server errors: one-off events, not states that get fixed


@dataclass
class Problem:
    key: str
    title: str      # one line, goes in the subject
    detail: str     # a few lines for the body: what it means and where to look


def enabled(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.alert_email and mail.can_send(s)) and not s.demo_mode


# --- server errors, counted in this process ------------------------------------------------------------------

_errors: Counter = Counter()
_errors_lock = threading.Lock()


def note_error(kind: str, route: str) -> None:
    with _errors_lock:
        _errors[(kind, route)] += 1


def _take_errors() -> Counter:
    with _errors_lock:
        out = _errors.copy()
        _errors.clear()
    return out


def _put_back(errors: Counter) -> None:
    with _errors_lock:
        _errors.update(errors)


class ErrorCounter:
    """ASGI middleware: counts requests that raise or answer 5xx, by route pattern (never the address)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        seen = {}

        async def watch(message):
            if message["type"] == "http.response.start":
                seen["status"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except Exception as e:
            note_error(type(e).__name__, _route(scope))
            raise
        if seen.get("status", 200) >= 500:
            note_error(f"HTTP {seen['status']}", _route(scope))


def _route(scope) -> str:
    route = scope.get("route")
    return getattr(route, "path", None) or getattr(route, "path_format", None) or "(no route)"


# --- checks --------------------------------------------------------------------------------------------------

def _check_url(url: str) -> str | None:
    """None if the address answers 200 with status ok, else what went wrong."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "vaundro-alerts"}),
                                    timeout=15) as r:
            body = r.read(2000)
        if json.loads(body or b"{}").get("status") not in ("ok", None):
            return "it answered, but not with status ok"
        return None
    except urllib.error.HTTPError as e:
        return f"it answered {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return f"no answer ({getattr(e, 'reason', e)})"
    except ValueError:
        return None  # answered 200 with something that isn't JSON: up


def check(db: Session, settings: Settings, errors: Counter) -> list[Problem]:
    found = []
    if settings.alert_watch_url:
        why = _check_url(settings.alert_watch_url)
        if why:
            why2 = _check_url(settings.alert_watch_url)  # one retry, so a single dropped request isn't an alert
            if why2:
                found.append(Problem("site_down", f"{settings.alert_watch_url} is not answering",
                                     f"Checked twice: {why2}. Look at the service's deploy logs on your host."))

    total = sum(errors.values())
    if total >= max(1, settings.alert_error_threshold):
        top = "\n".join(f"  {n} x {kind} on {route}" for (kind, route), n in errors.most_common(5))
        found.append(Problem(ERROR_KEY, f"{total} server errors in the last {settings.alert_check_minutes} minutes",
                             f"Requests that failed with a server error:\n{top}\n"
                             "The full error is in the app's logs on your host."))

    from app import backups, railway_audit
    found += [Problem(*h) for h in backups.health(db, settings)]
    r = railway_audit.status(db, settings)
    if r["stale"]:
        found.append(Problem("railway_audit_stale", "Copying Railway's audit log has stopped",
                             f"Last success: {r['last_success'] or 'never'}. Run `vaundro railway-audit copy` "
                             "to see why (docs/backups.md#railway)."))

    from app import ops_responses
    found += [Problem(*p) for p in ops_responses.problems(db, settings)]

    if settings.transcribe == "worker":
        waiting = db.scalar(text("SELECT count(*) FROM transcription_jobs WHERE status = 'queued' "
                                 "AND created_at < now() - interval '15 minutes'"))
        alive = db.scalar(text("SELECT count(*) FROM transcription_workers WHERE seen_at > now() - interval '5 minutes'"))
        if waiting and not alive:
            found.append(Problem("worker_down", f"{waiting} recording(s) waiting with no transcription worker",
                                 "No worker has checked in for 5 minutes. Look at the worker service's logs "
                                 "(docs/transcription.md)."))
    return found


# --- sending ---------------------------------------------------------------------------------------------------

def _send(settings: Settings, subject: str, body: str) -> bool:
    name = settings.app_name
    return mail.deliver(mail.Mail(settings.alert_email, f"[{name} alert] {subject}",
                                  body + f"\n\nSent by {name}'s alerts (ALERT_EMAIL). docs/alerts.md says how "
                                         "to change or stop them.\n"))


def run_once(db: Session, settings: Settings | None = None) -> list[Problem]:
    """Run the checks and send what's new, repeated or resolved. Returns the problems found."""
    settings = settings or get_settings()
    errors = _take_errors()
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}):
            _put_back(errors)
            return []
        try:
            problems = check(db, settings, errors)
            _record(db, settings, problems)
            from app import ops_responses
            ops_responses.remind_support(db, settings)
            return problems
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})


def _record(db: Session, settings: Settings, problems: list[Problem]) -> None:
    now = datetime.now(timezone.utc)
    repeat = timedelta(hours=max(1, settings.alert_repeat_hours))
    open_ = {row.key: row for row in db.execute(text("SELECT key, title, since, last_sent FROM alert_state"))}
    current = {p.key: p for p in problems}
    for p in problems:
        row = open_.get(p.key)
        if row is None:
            if _send(settings, p.title, p.detail):
                db.execute(text("INSERT INTO alert_state (key, title, since, last_sent) VALUES (:k, :t, :n, :n)"),
                           {"k": p.key, "t": p.title, "n": now})
        elif now - row.last_sent >= repeat:
            since = row.since.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if _send(settings, f"Still: {p.title}", f"{p.detail}\n\nThis started {since}."):
                db.execute(text("UPDATE alert_state SET title = :t, last_sent = :n WHERE key = :k"),
                           {"k": p.key, "t": p.title, "n": now})
    for key, row in open_.items():
        if key in current or not _can_check(key, settings):
            continue
        if key == ERROR_KEY or key in EVENT_KEYS:  # events: no "resolved" mail, just allow the next alert
            if now - row.last_sent >= timedelta(hours=1):
                db.execute(text("DELETE FROM alert_state WHERE key = :k"), {"k": key})
            continue
        since = row.since.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if _send(settings, f"Resolved: {row.title}", f"This is working again. It started {since}."):
            db.execute(text("DELETE FROM alert_state WHERE key = :k"), {"k": key})
    db.commit()


def _can_check(key: str, settings: Settings) -> bool:
    """Whether this service runs the check behind ``key``. Services share alert_state, so one that lacks the
    settings for a check (the transcription worker has no backup settings) must not mail "Resolved" for it."""
    from app import backups, railway_audit
    if key == "site_down":
        return bool(settings.alert_watch_url)
    if key.startswith("backup_"):
        return backups.enabled(settings)
    if key == "railway_audit_stale":
        return railway_audit.enabled(settings)
    if key in ("worker_down", "transcription_queue_stuck"):
        return settings.transcribe == "worker"
    return True


def send_test(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    return _send(settings, "Test", "This is a test alert. If you can read it, alerts reach you.")


# --- background thread ------------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop(interval: float) -> None:
    while not _stop.wait(interval):
        try:
            with SessionLocal() as db:
                run_once(db)
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Alert check crashed")


def start_background() -> bool:
    global _thread
    settings = get_settings()
    if not enabled(settings):
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(max(1, settings.alert_check_minutes) * 60,), name="alerts",
                               daemon=True)
    _thread.start()
    log.info("Alerts go to the address in ALERT_EMAIL, checked every %d minutes", settings.alert_check_minutes)
    return True


def stop_background() -> None:
    _stop.set()

"""Launch counts for the public demo: daily totals of a fixed list of events, nothing else.

Off unless USAGE_COUNTS=true *and* DEMO_MODE=true, so self-hosted Vaundro never counts
anything (and never sends anything anywhere: these rows stay in the demo's own database).

What is stored (migration 0013): per day and event name, how many times it happened and,
for demo events, how many demo copies did it for the first time. Never interview or
highlight text, search words, AI questions, keys, files, names, IP addresses, cookies or
any visitor id. ``usage_seen`` remembers which demo copy already counted an event so the
"first" number counts each copy once; its rows are deleted with the copy (within a day).

vaundro.com sends its few events (visits, link clicks, waitlist form sent) to ``POST /e`` with
``navigator.sendBeacon``: the body is just the event name. It sends them to the demo (this page's launch counts)
and to the hosted app (app.vaundro.com), whose /ops conversion funnel (app/funnel.py) starts from them. The
hosted app takes only the site's events: ``site_enabled()`` is on there (HOSTED=true), the demo
events stay demo-only, and self-hosted Vaundro still counts nothing.
"""
import base64
import secrets
import uuid
from datetime import date, timedelta

from sqlalchemy import text

from app.config import get_settings

# Sent by the vaundro.com pages (site/count.js). Only these are accepted from outside.
SITE_EVENTS = {
    "site_visit": "Visit to the site (arrived from another site or typed in)",
    "home_visit": "Homepage visited",
    "demo_cta": "Demo link clicked on the site",
    "github_click": "GitHub link clicked",
    "install_guide": "Installation guide link clicked",
    "waitlist_sent": "Waitlist form sent",
    "trial_cta": "Link to the hosted app (sign up, start a trial) clicked",
}
# Counted by the demo server itself.
DEMO_EVENTS = {
    "demo_created": "Demo copy created",
    "transcript_opened": "Transcript opened",
    "highlight_saved": "Highlight saved",
    "tag_applied": "Tag applied to a highlight",
    "sample_question": "AI sample question picked",
    "citation_opened": "Transcript opened from an AI citation",
    "search": "Search run",
    "report_created": "Report started",
    "report_pdf": "Report downloaded as PDF",
    "report_markdown": "Report downloaded as Markdown",
    "decision_created": "Decision note started",
    "comment_added": "Comment written",
}
EVENTS = {**SITE_EVENTS, **DEMO_EVENTS}
SITE_DAILY_CAP = 50_000  # per event per day: a script hammering /e can't push numbers past this


def enabled() -> bool:
    s = get_settings()
    return s.usage_counts and s.demo_mode


def site_enabled() -> bool:
    """Whether POST /e takes the site's events: on the demo with USAGE_COUNTS, and on the hosted service."""
    if enabled():
        return True
    from app import billing
    return billing.enabled()


def record(event: str, workspace_id: uuid.UUID | None = None, *, cap: int | None = None) -> None:
    """Add one to today's count for ``event``. Never raises: counting must not break a page.

    Runs in its own short transaction (not the caller's), so a rollback in the request
    can't lose the count and a failed count can't spoil the request.
    """
    if event in SITE_EVENTS:
        if not site_enabled():
            return
    elif not enabled() or event not in EVENTS:
        return
    from app.db import engine
    try:
        with engine.begin() as conn:
            first = 0
            if workspace_id is not None:
                first = conn.execute(text(
                    "INSERT INTO usage_seen (workspace_id, event) VALUES (:w, :e) "
                    "ON CONFLICT DO NOTHING"), {"w": workspace_id, "e": event}).rowcount
            conn.execute(text(
                "INSERT INTO usage_counts (day, event, total, firsts) VALUES (CURRENT_DATE, :e, 1, :f) "
                "ON CONFLICT (day, event) DO UPDATE SET total = usage_counts.total + 1, "
                "firsts = usage_counts.firsts + EXCLUDED.firsts "
                + ("WHERE usage_counts.total < :cap" if cap else "")),
                {"e": event, "f": first, **({"cap": cap} if cap else {})})
    except Exception:  # noqa: BLE001 (a count is never worth an error page)
        pass


def prune(db) -> int:
    """Delete daily totals older than USAGE_KEEP_DAYS. Called from the demo clean-up loop and, on the hosted
    service, from the billing notices loop."""
    keep = max(get_settings().usage_keep_days, 1)
    return db.execute(text("DELETE FROM usage_counts WHERE day < CURRENT_DATE - :n"), {"n": keep}).rowcount


def table(db, days: int = 30) -> tuple[list[date], dict[str, dict[date, tuple[int, int]]]]:
    """Last ``days`` days, newest first, and {event: {day: (total, firsts)}}."""
    today = db.execute(text("SELECT CURRENT_DATE")).scalar_one()
    days_list = [today - timedelta(days=i) for i in range(days)]
    rows = db.execute(text("SELECT day, event, total, firsts FROM usage_counts WHERE day > :since"),
                      {"since": today - timedelta(days=days)}).all()
    out: dict[str, dict[date, tuple[int, int]]] = {e: {} for e in EVENTS}
    for r in rows:
        if r.event in out:
            out[r.event][r.day] = (r.total, r.firsts)
    return days_list, out


def password_ok(authorization: str | None) -> bool:
    """HTTP Basic auth against USAGE_VIEW_PASSWORD (any user name)."""
    want = get_settings().usage_view_password
    if not want or not authorization or not authorization.lower().startswith("basic "):
        return False
    try:
        _, _, given = base64.b64decode(authorization[6:].strip()).decode().partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(given.encode(), want.encode())

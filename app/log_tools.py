"""Filters and CSV export for the activity log and the transcript access log (Team and Business plans on
the hosted service, billing feature "log_tools"; every self-hosted server has them).

Filters: who (part of the email address), what (an action, or how a transcript was opened), and a range
of days in UTC, like the logs' times. The CSV holds the filtered entries, newest first, up to MAX_ROWS;
downloading one is itself written to the activity log.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import Response

MAX_ROWS = 100_000
BATCH = 2_000


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


@dataclass
class LogFilter:
    who: str = ""
    what: str = ""
    since: date | None = None
    until: date | None = None

    @classmethod
    def from_request(cls, request: Request) -> "LogFilter":
        q = request.query_params
        return cls(who=(q.get("who") or "").strip()[:200], what=(q.get("what") or "").strip()[:100],
                   since=_day(q.get("from")), until=_day(q.get("to")))

    @property
    def active(self) -> bool:
        return bool(self.who or self.what or self.since or self.until)

    @property
    def query(self) -> str:
        """The filter as a query string (no leading ?), for links that keep it."""
        return urlencode({k: v for k, v in (("who", self.who), ("what", self.what),
                                            ("from", self.since.isoformat() if self.since else ""),
                                            ("to", self.until.isoformat() if self.until else "")) if v})

    def apply(self, q, model, what_column):
        """Narrow a select() on AuditEvent or TranscriptView."""
        if self.who:
            like = "%" + self.who.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            q = q.where(model.actor_email.ilike(like, escape="\\"))
        if self.what:
            q = q.where(what_column == self.what)
        if self.since:
            q = q.where(model.created_at >= datetime.combine(self.since, time.min, timezone.utc))
        if self.until:
            q = q.where(model.created_at < datetime.combine(self.until + timedelta(days=1), time.min, timezone.utc))
        return q


def _cell(value) -> str:
    """A CSV cell that a spreadsheet won't run as a formula."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def csv_response(filename: str, header: list[str], rows) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for row in rows:
        w.writerow([_cell(v) for v in row])
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})


def all_rows(fetch):
    """Every entry a paged fetch(before, limit) returns, newest first, up to MAX_ROWS."""
    before, out = None, []
    while len(out) < MAX_ROWS:
        batch = fetch(before, min(BATCH, MAX_ROWS - len(out)))
        out.extend(batch)
        if len(batch) < BATCH:
            break
        before = batch[-1].id
    return out

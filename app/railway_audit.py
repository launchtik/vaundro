"""Copy Railway's audit log into this database, where it is kept for at least a year.

Railway's audit log records who opened the server or database (``ContainerAccess.*``
events: the database tab, SSH, shells), deploys, variable changes, members and tokens.
Railway keeps it 48 hours on Trial/Hobby and 30 days on Pro, which is shorter than the
year our privacy policy promises for admin access logs. So, when ``RAILWAY_AUDIT_TOKEN``
is set, a background thread reads the log through Railway's public GraphQL API every
``RAILWAY_AUDIT_INTERVAL_MINUTES`` (default 6 hours, well inside the 48-hour window)
and adds new entries to ``railway_audit_events`` (append-only, no change or delete for a
year; duplicates are skipped by Railway's id). Each run is noted in ``railway_audit_runs``.

Run by hand: ``vaundro railway-audit copy`` / ``status`` / ``list``.

The token is never logged or stored. Error messages are cut short and scrubbed of it.
"""
import json
import logging
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import SessionLocal, engine
from app.models import RailwayAuditEvent, RailwayAuditRun

log = logging.getLogger("vaundro.railway_audit")

PAGE_SIZE = 100
MAX_PAGES = 200          # 20,000 entries per run; a 48-hour window is far smaller
LOCK_KEY = 7_202_612     # pg advisory lock, so two containers never copy at once
STALE_AFTER = timedelta(hours=24)  # Railway drops entries after 48h; warn with a day to spare

LOGS_QUERY = """
query($workspaceId: String!, $first: Int, $after: String) {
  auditLogs(workspaceId: $workspaceId, first: $first, after: $after, sort: desc) {
    edges { node { id eventType createdAt workspaceId projectId environmentId payload context } }
    pageInfo { endCursor hasNextPage }
  }
}"""
PROJECT_QUERY = "query($id: String!) { project(id: $id) { workspaceId } }"

# post(url, body, headers) -> parsed JSON. Swapped out in tests.
Post = Callable[[str, dict, dict], dict]


class RailwayAuditError(Exception):
    pass


def enabled(settings: Settings | None = None) -> bool:
    return (settings or get_settings()).railway_audit_token is not None


def _post(url: str, body: dict, headers: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise RailwayAuditError(f"Railway API answered HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise RailwayAuditError(f"could not reach the Railway API: {getattr(e, 'reason', e)}") from None


class _Client:
    def __init__(self, settings: Settings, post: Post):
        self.url = settings.railway_api_url
        self.token = settings.railway_audit_token.get_secret_value()
        self.post = post

    def query(self, query: str, variables: dict) -> dict:
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.token}",
                   "User-Agent": "vaundro-railway-audit"}
        data = self.post(self.url, {"query": query, "variables": variables}, headers)
        if data.get("errors"):
            msg = "; ".join(str(e.get("message", e)) for e in data["errors"])[:300]
            raise RailwayAuditError(f"Railway API error: {msg}".replace(self.token, "[token]"))
        return data["data"]


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _scope(settings: Settings) -> str | None:
    """Project id to keep (plus workspace-level entries), or None for every project."""
    pid = settings.railway_audit_project_id or settings.railway_project_id
    return None if pid in (None, "all") else pid


def copy_once(db: Session, settings: Settings | None = None, post: Post = _post) -> RailwayAuditRun:
    """Read every entry Railway still has and store the new ones. Returns the run row (committed)."""
    settings = settings or get_settings()
    if not enabled(settings):
        raise RailwayAuditError("RAILWAY_AUDIT_TOKEN is not set")
    with engine.connect() as lock:  # session-level lock held on its own connection for the whole run
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}):
            raise RailwayAuditError("another copy is running")
        try:
            return _copy(db, settings, post)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})


def _copy(db: Session, settings: Settings, post: Post) -> RailwayAuditRun:
    run = RailwayAuditRun()
    db.add(run)
    db.commit()
    try:
        client = _Client(settings, post)
        workspace_id = settings.railway_audit_workspace_id
        project_id = _scope(settings)
        if not workspace_id:
            pid = settings.railway_project_id or project_id
            if not pid:
                raise RailwayAuditError("set RAILWAY_AUDIT_WORKSPACE_ID (RAILWAY_PROJECT_ID is not set either)")
            project = client.query(PROJECT_QUERY, {"id": pid}).get("project")
            if not project:
                raise RailwayAuditError("the token cannot see this Railway project")
            workspace_id = project["workspaceId"]
        after = None
        for _ in range(MAX_PAGES):
            page = client.query(LOGS_QUERY, {"workspaceId": workspace_id, "first": PAGE_SIZE, "after": after})
            logs = page["auditLogs"]
            rows = []
            for edge in logs["edges"]:
                n = edge["node"]
                if project_id and n.get("projectId") not in (None, project_id):
                    continue
                rows.append({"id": n["id"], "created_at": _parse_time(n["createdAt"]), "event_type": n["eventType"],
                             "workspace_id": n.get("workspaceId") or workspace_id, "project_id": n.get("projectId"),
                             "environment_id": n.get("environmentId"), "payload": n.get("payload") or {},
                             "context": n.get("context") or {}})
            run.fetched += len(rows)
            if rows:
                stmt = insert(RailwayAuditEvent).values(rows).on_conflict_do_nothing(index_elements=["id"])
                run.added += len(db.execute(stmt.returning(RailwayAuditEvent.id)).all())
            info = logs["pageInfo"]
            if not info.get("hasNextPage") or not info.get("endCursor"):
                break
            after = info["endCursor"]
        else:
            raise RailwayAuditError(f"stopped after {MAX_PAGES} pages")
        run.ok = True
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.info("Railway audit log: %d entries read, %d new", run.fetched, run.added)
    except Exception as e:  # noqa: BLE001 - record any failure, then re-raise
        db.rollback()  # entries from this run are not saved; the next run reads them again
        msg = str(e) if isinstance(e, RailwayAuditError) else f"{type(e).__name__}: {e}"
        if settings.railway_audit_token:
            msg = msg.replace(settings.railway_audit_token.get_secret_value(), "[token]")
        run = db.merge(run)
        run.ok, run.fetched, run.added = False, 0, 0
        run.error = msg[:500]
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.warning("Railway audit log copy failed: %s", run.error)
        raise RailwayAuditError(run.error) from None
    return run


def status(db: Session, settings: Settings | None = None) -> dict:
    """What an operator needs to see that copying keeps working. No entry contents."""
    settings = settings or get_settings()
    last_ok = db.scalar(select(func.max(RailwayAuditRun.finished_at)).where(RailwayAuditRun.ok))
    last = db.scalars(select(RailwayAuditRun).order_by(RailwayAuditRun.id.desc()).limit(1)).first()
    now = datetime.now(timezone.utc)
    on = enabled(settings)
    return {
        "enabled": on,
        "interval_minutes": settings.railway_audit_interval_minutes,
        "last_success": last_ok.isoformat(timespec="seconds") if last_ok else None,
        "last_run_ok": last.ok if last and last.finished_at else None,
        "stale": on and (last_ok is None or now - last_ok > STALE_AFTER),
        "entries_kept": db.scalar(select(func.count()).select_from(RailwayAuditEvent)),
    }


# --- background thread ------------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop(interval: float, first_delay: float) -> None:
    wait = first_delay
    while not _stop.wait(wait):
        try:
            with SessionLocal() as db:
                copy_once(db)
        except RailwayAuditError:
            pass  # already logged and recorded
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Railway audit log copy crashed")
        wait = interval


def start_background(first_delay: float = 60) -> bool:
    """Start the copying thread if a token is set. Safe to call more than once."""
    global _thread
    settings = get_settings()
    if not enabled(settings) or settings.railway_audit_interval_minutes <= 0:
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(settings.railway_audit_interval_minutes * 60, first_delay),
                               name="railway-audit-copy", daemon=True)
    _thread.start()
    log.info("Copying Railway's audit log every %d minutes", settings.railway_audit_interval_minutes)
    return True


def stop_background() -> None:
    _stop.set()

"""Nightly encrypted copy of the database to S3-compatible storage, such as Cloudflare R2.

When the BACKUP_* settings are set (docs/backups.md), a background thread runs once a day at
BACKUP_HOUR_UTC: ``pg_dump -Fc`` of the whole database, encrypted with ``age`` to BACKUP_AGE_RECIPIENT
(a public key: the server can encrypt but never decrypt), then uploaded as one object named
``<BACKUP_PREFIX>vaundro-<UTC time>.dump.age``. The plain dump never touches the disk; only the
encrypted file does, in a temporary directory deleted after the upload.

Beside each copy goes ``<same name>.manifest.json.age``, also encrypted: every table's row count and checksum,
taken in the same database snapshot as the dump. The copy is then downloaded again and its SHA-256 compared,
so a run only counts as a success once the stored copy is known to be whole. ``python3 -m app.restore``
(on your own computer, with the private key) restores a copy into an empty database and checks every table
against its manifest.

Nothing is ever deleted from the bucket by Vaundro: set a lifecycle rule on the bucket for how long
copies are kept, and give the access key write access only to that bucket.

Each run is noted in ``backup_runs``. ``/healthz/backup`` and ``vaundro backup status`` say when the
last copy succeeded; ``stale`` turns true after 26 hours without one.

Run by hand: ``vaundro backup run`` / ``status`` / ``list`` / ``fetch KEY``. Restoring: docs/backups.md.
``health()`` feeds the email alerts (app/alerts.py): set up but can't run, stale, or a copy that shrank.

The storage secret and the database password are never logged or stored.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import restore as restore_check
from app.backup_store import (DUMP_SUFFIX, BackupError, Bucket, copies, local_http, manifest_key,  # noqa: F401
                              sha256_file)
from app.backup_store import sign as _sign
from app.config import Settings, get_settings
from app.db import SessionLocal, engine
from app.models import BackupRun

log = logging.getLogger("vaundro.backups")

LOCK_KEY = 7_202_613            # pg advisory lock, so two containers never back up at once
STALE_AFTER = timedelta(hours=26)
SHRINK_RATIO = 0.5              # a copy under half the size of the one before is worth a look
SHRINK_MIN_BYTES = 64 * 1024    # ...once copies are big enough for the size to mean something
RECIPIENT = re.compile(r"^age1[0-9a-z]{58}$")


def enabled(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.backup_s3_endpoint and s.backup_s3_bucket and s.backup_s3_access_key_id
                and s.backup_s3_secret_access_key and s.backup_age_recipient)


def problems(settings: Settings | None = None) -> list[str]:
    """What stops a backup from running here, in words for the operator."""
    s = settings or get_settings()
    out = []
    if not enabled(s):
        out.append("set BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY_ID, "
                   "BACKUP_S3_SECRET_ACCESS_KEY and BACKUP_AGE_RECIPIENT")
    elif s.backup_age_recipient.strip().startswith("age1pq1"):
        out.append("BACKUP_AGE_RECIPIENT is a post-quantum age key (age1pq1...); make a classic one with "
                   "age-keygen -pq=false and use its 62-character age1... public key")
    elif not RECIPIENT.match(s.backup_age_recipient.strip()):
        out.append("BACKUP_AGE_RECIPIENT must be an age public key (age1..., from age-keygen -pq=false)")
    if s.backup_s3_endpoint and not (s.backup_s3_endpoint.startswith("https://") or local_http(s.backup_s3_endpoint)):
        out.append("BACKUP_S3_ENDPOINT must start with https://")
    for tool in ("pg_dump", "age"):
        if shutil.which(tool) is None:
            out.append(f"{tool} is not installed in this container")
    return out


# --- S3 requests (app/backup_store.py, shared with the restore script) ----------------------------------------

def bucket(settings: Settings) -> Bucket:
    return Bucket(settings.backup_s3_endpoint or "", settings.backup_s3_bucket or "",
                  settings.backup_s3_access_key_id or "",
                  settings.backup_s3_secret_access_key.get_secret_value() if settings.backup_s3_secret_access_key
                  else "", settings.backup_s3_region or "auto", settings.backup_prefix or "")


def sign(method: str, url: str, headers: dict, settings: Settings, payload_hash: str = "UNSIGNED-PAYLOAD",
         when: datetime | None = None) -> dict:
    """Headers for one signed request (AWS Signature Version 4, which R2 accepts)."""
    b = bucket(settings)
    return _sign(method, url, headers, access_key_id=b.access_key_id, secret=b.secret_access_key,
                 region=b.region, payload_hash=payload_hash, when=when)


def upload(settings: Settings, path: str, key: str) -> None:
    bucket(settings).upload(path, key)


def list_copies(settings: Settings | None = None) -> list[dict]:
    """Every object under BACKUP_PREFIX, newest first: key, size, modified."""
    return bucket(settings or get_settings()).list()


def fetch(settings: Settings, key: str, path: str) -> int:
    """Download one copy (still encrypted) to path. Returns its size."""
    return bucket(settings).fetch(key, path)[0]


# --- making a copy ------------------------------------------------------------------------------------------

def _pg_env(database_url: str) -> dict:
    """libpq settings for pg_dump, so the password never appears in a command line."""
    u = make_url(database_url)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    for var, value in (("PGHOST", u.host), ("PGPORT", u.port), ("PGUSER", u.username),
                       ("PGPASSWORD", u.password), ("PGDATABASE", u.database)):
        if value is not None:
            env[var] = str(value)
    if sslmode := u.query.get("sslmode"):
        env["PGSSLMODE"] = sslmode if isinstance(sslmode, str) else sslmode[0]
    return env


def _scrub(msg: str, settings: Settings) -> str:
    for secret in (settings.backup_s3_secret_access_key and settings.backup_s3_secret_access_key.get_secret_value(),
                   make_url(settings.database_url).password):
        if secret:
            msg = msg.replace(secret, "[secret]")
    return msg.strip()[:500]


def _encrypt(settings: Settings, data: bytes, path: str) -> None:
    r = subprocess.run(["age", "-r", settings.backup_age_recipient.strip(), "-o", path], input=data,
                       capture_output=True)
    if r.returncode != 0:
        raise BackupError("age failed: " + _scrub(r.stderr.decode("utf-8", "replace"), settings))


def dump_encrypted(settings: Settings, path: str, snapshot: str | None = None) -> int:
    """pg_dump piped straight into age; only the encrypted file is written. Returns its size.

    With ``snapshot`` (from pg_export_snapshot), the dump sees exactly the data that transaction sees."""
    cmd = ["pg_dump", "-Fc", "--no-owner", "--no-privileges"] + ([f"--snapshot={snapshot}"] if snapshot else [])
    dump = subprocess.Popen(cmd, env=_pg_env(settings.database_url), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    enc = subprocess.Popen(["age", "-r", settings.backup_age_recipient.strip(), "-o", path],
                           stdin=dump.stdout, stderr=subprocess.PIPE)
    dump.stdout.close()  # age owns the pipe now
    _, enc_err = enc.communicate()
    dump_err = dump.stderr.read()
    dump.wait()
    if dump.returncode != 0:
        raise BackupError("pg_dump failed: " + _scrub(dump_err.decode("utf-8", "replace"), settings))
    if enc.returncode != 0:
        raise BackupError("age failed: " + _scrub(enc_err.decode("utf-8", "replace"), settings))
    return os.path.getsize(path)


def dump_with_manifest(settings: Settings, path: str) -> dict:
    """Encrypted dump at path, plus what the restore checks it against: every table's row count and checksum,
    taken in the same snapshot as the dump (app/restore.py). Returns the manifest (not yet encrypted)."""
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        snapshot = conn.scalar(text("SELECT pg_export_snapshot()"))
        for name, value in restore_check.CHECK_SETTINGS.items():
            conn.execute(text("SELECT set_config(:n, :v, true)"), {"n": name, "v": value})
        size = dump_encrypted(settings, path, snapshot)  # the snapshot stays open until the dump is done
        columns = conn.execute(text(restore_check.COLUMNS_SQL)).all()
        tables = restore_check.tables_from_rows(conn.execute(text(restore_check.checksum_sql(columns))).all())
        version = conn.scalar(text("SELECT version_num FROM alembic_version")) if "alembic_version" in tables else None
        server = conn.scalar(text("SHOW server_version"))
        conn.rollback()
    return {"format": restore_check.MANIFEST_FORMAT, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dump_bytes": size, "dump_sha256": sha256_file(path), "alembic_version": version,
            "postgres_version": server, "tables": tables}


def run_once(db: Session, settings: Settings | None = None) -> BackupRun:
    """Make one encrypted copy and upload it. Returns the run row (committed)."""
    settings = settings or get_settings()
    if found := problems(settings):
        raise BackupError("; ".join(found))
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}):
            raise BackupError("another backup is running")
        try:
            return _run(db, settings)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})


def _run(db: Session, settings: Settings) -> BackupRun:
    run = BackupRun()
    db.add(run)
    db.commit()
    key = f"{settings.backup_prefix or ''}vaundro-{datetime.now(timezone.utc):%Y-%m-%dT%H%M%SZ}{DUMP_SUFFIX}"
    store = bucket(settings)
    try:
        with tempfile.TemporaryDirectory(prefix="vaundro-backup-") as tmp:
            path = os.path.join(tmp, "copy.dump.age")
            manifest = dump_with_manifest(settings, path)
            manifest["dump"] = key.rsplit("/", 1)[-1]
            mpath = os.path.join(tmp, "copy.manifest.json.age")
            _encrypt(settings, json.dumps(manifest, sort_keys=True).encode(), mpath)
            store.upload(path, key)
            store.upload(mpath, manifest_key(key))
            # Read the copy back and check it arrived whole, so a copy that can't be restored is a failed run.
            size, digest = store.fetch(key, os.path.join(tmp, "check.dump.age"))
            if (size, digest) != (manifest["dump_bytes"], manifest["dump_sha256"]):
                raise BackupError(f"the stored copy differs from the one uploaded ({size} of "
                                  f"{manifest['dump_bytes']} bytes, or the SHA-256 differs)")
        run.ok, run.key, run.bytes = True, key, manifest["dump_bytes"]
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.info("Backup uploaded and read back: %s (%d bytes, %d tables)", key, run.bytes, len(manifest["tables"]))
    except Exception as e:  # noqa: BLE001 - record any failure, then re-raise
        db.rollback()
        msg = str(e) if isinstance(e, BackupError) else f"{type(e).__name__}: {e}"
        run = db.merge(run)
        run.ok, run.error = False, _scrub(msg, settings)
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.warning("Backup failed: %s", run.error)
        raise BackupError(run.error) from None
    return run


def status(db: Session, settings: Settings | None = None) -> dict:
    """What an operator needs to see that backups keep working. No contents, no keys."""
    settings = settings or get_settings()
    last_ok = db.scalars(select(BackupRun).where(BackupRun.ok).order_by(BackupRun.id.desc()).limit(1)).first()
    last = db.scalars(select(BackupRun).order_by(BackupRun.id.desc()).limit(1)).first()
    on = enabled(settings)
    now = datetime.now(timezone.utc)
    return {
        "enabled": on,
        "hour_utc": settings.backup_hour_utc,
        "last_success": last_ok.finished_at.isoformat(timespec="seconds") if last_ok else None,
        "last_size_bytes": last_ok.bytes if last_ok else None,
        "last_run_ok": last.ok if last and last.finished_at else None,
        "last_error": last.error if last and last.finished_at and not last.ok else None,
        "stale": on and (last_ok is None or now - last_ok.finished_at > STALE_AFTER),
        "runs": db.scalar(select(func.count()).select_from(BackupRun)),
    }


def health(db: Session, settings: Settings | None = None) -> list[tuple[str, str, str]]:
    """Backup problems worth an email (app/alerts.py): (key, one-line title, a few lines on what to do)."""
    settings = settings or get_settings()
    if not enabled(settings):
        return []
    out = []
    if found := problems(settings):
        out.append(("backup_setup", "Nightly database copies are set up but can't run",
                    "; ".join(found) + ".\nFix the settings or the image, then run `vaundro backup run` "
                    "(docs/backups.md)."))
    st = status(db, settings)
    if st["stale"]:
        out.append(("backup_stale", "The nightly database copy has not succeeded for over a day",
                    f"Last success: {st['last_success'] or 'never'}. Last error: {st['last_error'] or '-'}.\n"
                    "Run `vaundro backup run` to see why (docs/backups.md)."))
    last_two = db.scalars(select(BackupRun).where(BackupRun.ok).order_by(BackupRun.id.desc()).limit(2)).all()
    if len(last_two) == 2 and last_two[1].bytes and last_two[1].bytes >= SHRINK_MIN_BYTES \
            and (last_two[0].bytes or 0) < last_two[1].bytes * SHRINK_RATIO:
        new, old = last_two
        out.append(("backup_shrank", "The latest database copy is less than half the size of the one before",
                    f"{new.key}: {new.bytes} bytes; {old.key}: {old.bytes} bytes.\n"
                    "If nobody deleted a lot of data, restore it into a scratch database to check it "
                    "(docs/backups.md, Restore drill)."))
    return out


# --- background thread ------------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def seconds_until(hour_utc: int, now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    nxt = now.replace(hour=hour_utc % 24, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


def last_slot(hour_utc: int, now: datetime | None = None) -> datetime:
    """The most recent scheduled copy time at or before now."""
    now = now or datetime.now(timezone.utc)
    return now + timedelta(seconds=seconds_until(hour_utc, now)) - timedelta(days=1)


def _due(db: Session, since: datetime) -> bool:
    last_ok = db.scalar(select(func.max(BackupRun.finished_at)).where(BackupRun.ok))
    return last_ok is None or last_ok < since


def _loop(first_delay: float) -> None:
    # After a start, catch up if no copy succeeded since the last scheduled hour; then copy daily at the hour,
    # skipping only a copy made in the last hour (another container). Before 21 Dec 2026 both used "none in
    # 20 hours", so a catch-up after a morning deploy skipped that evening's copy and none ran for ~39 hours.
    wait, since = first_delay, lambda: last_slot(get_settings().backup_hour_utc)
    while not _stop.wait(wait):
        try:
            with SessionLocal() as db:
                if _due(db, since()):
                    run_once(db)
        except BackupError:
            pass  # already logged and recorded
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Backup crashed")
        wait, since = seconds_until(get_settings().backup_hour_utc), \
            lambda: datetime.now(timezone.utc) - timedelta(hours=1)


def start_background(first_delay: float = 900) -> bool:
    """Start the nightly backup thread if backups are set up. Safe to call more than once."""
    global _thread
    settings = get_settings()
    if not enabled(settings) or settings.demo_mode:
        return False
    if found := problems(settings):
        log.warning("Backups are set up but can't run: %s", "; ".join(found))
        return False
    if _thread and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(first_delay,), name="backup", daemon=True)
    _thread.start()
    log.info("Backing up the database every day at %02d:00 UTC", settings.backup_hour_utc)
    return True


def stop_background() -> None:
    _stop.set()

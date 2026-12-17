"""Nightly encrypted copy of the database to S3-compatible storage, such as Cloudflare R2.

When the BACKUP_* settings are set (docs/backups.md), a background thread runs once a day at
BACKUP_HOUR_UTC: ``pg_dump -Fc`` of the whole database, encrypted with ``age`` to BACKUP_AGE_RECIPIENT
(a public key: the server can encrypt but never decrypt), then uploaded as one object named
``<BACKUP_PREFIX>vaundro-<UTC time>.dump.age``. The plain dump never touches the disk; only the
encrypted file does, in a temporary directory deleted after the upload.

Nothing is ever deleted from the bucket by Vaundro: set a lifecycle rule on the bucket for how long
copies are kept, and give the access key write access only to that bucket.

Each run is noted in ``backup_runs``. ``/healthz/backup`` and ``vaundro backup status`` say when the
last copy succeeded; ``stale`` turns true after 26 hours without one.

Run by hand: ``vaundro backup run`` / ``status`` / ``list`` / ``fetch KEY``. Restoring is in
docs/backups.md: decrypt with ``age -d -i key.txt`` and pipe into ``pg_restore``.

The storage secret and the database password are never logged or stored.
"""
import hashlib
import hmac
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import SessionLocal, engine
from app.models import BackupRun

log = logging.getLogger("vaundro.backups")

LOCK_KEY = 7_202_613            # pg advisory lock, so two containers never back up at once
STALE_AFTER = timedelta(hours=26)
RECIPIENT = re.compile(r"^age1[0-9a-z]{58}$")
TIMEOUT = 600                   # seconds for one HTTP request to the storage


class BackupError(Exception):
    pass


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
    elif not RECIPIENT.match(s.backup_age_recipient.strip()):
        out.append("BACKUP_AGE_RECIPIENT must be an age public key (age1..., from age-keygen)")
    if s.backup_s3_endpoint and not (s.backup_s3_endpoint.startswith("https://") or _local(s.backup_s3_endpoint)):
        out.append("BACKUP_S3_ENDPOINT must start with https://")
    for tool in ("pg_dump", "age"):
        if shutil.which(tool) is None:
            out.append(f"{tool} is not installed in this container")
    return out


def _local(url: str) -> bool:
    """Plain http is allowed only to this machine (a local MinIO, or the tests)."""
    return urllib.parse.urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1") and url.startswith("http://")


# --- S3 requests (AWS Signature Version 4, which R2 and other S3-compatible services accept) ----------------

def _quote(s: str) -> str:
    return urllib.parse.quote(s, safe="-_.~")


def sign(method: str, url: str, headers: dict, settings: Settings, payload_hash: str = "UNSIGNED-PAYLOAD",
         when: datetime | None = None) -> dict:
    """Headers for one signed request: the given ones plus Host, X-Amz-Date, X-Amz-Content-Sha256 and
    Authorization."""
    when = when or datetime.now(timezone.utc)
    amz_date, day = when.strftime("%Y%m%dT%H%M%SZ"), when.strftime("%Y%m%d")
    region, service = settings.backup_s3_region or "auto", "s3"
    parts = urllib.parse.urlsplit(url)
    path = "/".join(_quote(urllib.parse.unquote(seg)) for seg in (parts.path or "/").split("/"))
    query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in
                     sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)))
    out = {**headers, "Host": parts.netloc, "X-Amz-Date": amz_date, "X-Amz-Content-Sha256": payload_hash}
    canon = {k.lower(): " ".join(str(v).split()) for k, v in out.items()}
    signed = ";".join(sorted(canon))
    request = "\n".join([method, path, query, *(f"{k}:{canon[k]}" for k in sorted(canon)), "", signed, payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(request.encode()).hexdigest()])
    key = ("AWS4" + settings.backup_s3_secret_access_key.get_secret_value()).encode()
    for part in (day, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={settings.backup_s3_access_key_id}/{scope}, "
                            f"SignedHeaders={signed}, Signature={signature}")
    return out


def _url(settings: Settings, key: str = "", query: str = "") -> str:
    base = settings.backup_s3_endpoint.rstrip("/") + "/" + _quote(settings.backup_s3_bucket)
    if key:
        base += "/" + "/".join(_quote(seg) for seg in key.split("/"))
    return base + (f"?{query}" if query else "")


def _send(method: str, url: str, settings: Settings, body=None, headers: dict | None = None):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers=sign(method, url, headers or {}, settings))
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        detail = e.read(300).decode("utf-8", "replace")
        code = re.search(r"<Code>([^<]+)</Code>", detail)
        raise BackupError(f"storage said {e.code}" + (f" ({code.group(1)})" if code else "")) from None
    except urllib.error.URLError as e:
        raise BackupError(f"could not reach the storage: {e.reason}") from None


def upload(settings: Settings, path: str, key: str) -> None:
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        _send("PUT", _url(settings, key), settings, body=f,
              headers={"Content-Length": str(size), "Content-Type": "application/octet-stream"}).close()


def list_copies(settings: Settings | None = None) -> list[dict]:
    """Every object under BACKUP_PREFIX, newest first: key, size, modified."""
    settings = settings or get_settings()
    out, token = [], None
    while True:
        q = {"list-type": "2", "prefix": settings.backup_prefix or ""}
        if token:
            q["continuation-token"] = token
        with _send("GET", _url(settings, query=urllib.parse.urlencode(q)), settings) as r:
            root = ET.fromstring(r.read())
        ns = {"s3": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
        p = "s3:" if ns else ""
        for c in root.findall(f"{p}Contents", ns):
            out.append({"key": c.findtext(f"{p}Key", namespaces=ns),
                        "size": int(c.findtext(f"{p}Size", "0", namespaces=ns)),
                        "modified": c.findtext(f"{p}LastModified", namespaces=ns)})
        if root.findtext(f"{p}IsTruncated", namespaces=ns) != "true":
            break
        token = root.findtext(f"{p}NextContinuationToken", namespaces=ns)
    return sorted(out, key=lambda c: c["key"], reverse=True)


def fetch(settings: Settings, key: str, path: str) -> int:
    """Download one copy (still encrypted) to path. Returns its size."""
    n = 0
    with _send("GET", _url(settings, key), settings) as r, open(path, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            n += len(chunk)
    return n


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


def dump_encrypted(settings: Settings, path: str) -> int:
    """pg_dump piped straight into age; only the encrypted file is written. Returns its size."""
    dump = subprocess.Popen(["pg_dump", "-Fc", "--no-owner", "--no-privileges"], env=_pg_env(settings.database_url),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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
    key = f"{settings.backup_prefix or ''}vaundro-{datetime.now(timezone.utc):%Y-%m-%dT%H%M%SZ}.dump.age"
    try:
        with tempfile.TemporaryDirectory(prefix="vaundro-backup-") as tmp:
            path = os.path.join(tmp, "copy.dump.age")
            size = dump_encrypted(settings, path)
            upload(settings, path, key)
        run.ok, run.key, run.bytes = True, key, size
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.info("Backup uploaded: %s (%d bytes)", key, size)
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


# --- background thread ------------------------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def seconds_until(hour_utc: int, now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    nxt = now.replace(hour=hour_utc % 24, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


def _due(db: Session) -> bool:
    last_ok = db.scalar(select(func.max(BackupRun.finished_at)).where(BackupRun.ok))
    return last_ok is None or datetime.now(timezone.utc) - last_ok > timedelta(hours=20)


def _loop(first_delay: float) -> None:
    wait = first_delay  # catch up shortly after a start if the last copy is old, then daily at the hour
    while not _stop.wait(wait):
        try:
            with SessionLocal() as db:
                if _due(db):
                    run_once(db)
        except BackupError:
            pass  # already logged and recorded
        except Exception:  # noqa: BLE001 - the thread must keep going
            log.exception("Backup crashed")
        wait = seconds_until(get_settings().backup_hour_utc)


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

"""Nightly encrypted off-site copy (app/backups.py). Uses a fake S3 server on this machine, never real storage."""
import http.server
import os
import shutil
import subprocess
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app import backups
from app.config import Settings
from app.db import SessionLocal, engine
from app.models import BackupRun

SECRET = "test-secret-key-do-not-leak-1234567890"
HAVE_TOOLS = all(shutil.which(t) for t in ("pg_dump", "pg_restore", "age", "age-keygen"))


# --- signing: the worked examples in AWS's Signature Version 4 docs for S3 ----------------------------------

def _aws(**kw):
    return Settings(backup_s3_access_key_id="AKIAIOSFODNN7EXAMPLE",
                    backup_s3_secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                    backup_s3_region="us-east-1", **kw)


def test_signature_matches_aws_example_get_object():
    h = backups.sign("GET", "https://examplebucket.s3.amazonaws.com/test.txt", {"Range": "bytes=0-9"}, _aws(),
                     payload_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                     when=datetime(2013, 5, 24, tzinfo=timezone.utc))
    assert h["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")


def test_signature_matches_aws_example_list_objects():
    h = backups.sign("GET", "https://examplebucket.s3.amazonaws.com/?max-keys=2&prefix=J", {}, _aws(),
                     payload_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                     when=datetime(2013, 5, 24, tzinfo=timezone.utc))
    assert h["Authorization"].endswith(
        "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


# --- settings -------------------------------------------------------------------------------------------------

def test_off_by_default_and_problems_are_named():
    assert not backups.enabled(Settings())
    s = Settings(backup_s3_endpoint="http://storage.example.com", backup_s3_bucket="b",
                 backup_s3_access_key_id="k", backup_s3_secret_access_key="s", backup_age_recipient="not-a-key")
    found = " ".join(backups.problems(s))
    assert "age public key" in found and "https://" in found
    assert not backups.start_background()  # not set up here, so no thread


def test_post_quantum_key_gets_its_own_hint():
    s = Settings(backup_s3_endpoint="https://storage.example.com", backup_s3_bucket="b",
                 backup_s3_access_key_id="k", backup_s3_secret_access_key="s",
                 backup_age_recipient="age1pq1" + "q" * 1950)
    found = " ".join(backups.problems(s))
    assert "post-quantum" in found and "-pq=false" in found


def test_next_run_is_at_the_hour():
    now = datetime(2027, 1, 12, 17, 30, tzinfo=timezone.utc)
    assert backups.seconds_until(18, now) == 30 * 60
    assert backups.seconds_until(17, now) == 23.5 * 3600


# --- a fake S3 bucket ------------------------------------------------------------------------------------------

class FakeS3(http.server.BaseHTTPRequestHandler):
    objects: dict = {}
    fail_with: int | None = None
    corrupt_reads = False   # hand back a damaged copy, as a broken store might
    auths: list = []

    def log_message(self, *a):
        pass

    def _key(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        assert path.startswith("/bucket")
        return path[len("/bucket/"):]

    def do_PUT(self):
        self.auths.append(self.headers["Authorization"])
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.fail_with:
            self.send_response(self.fail_with)
            msg = b"<Error><Code>AccessDenied</Code></Error>"
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        self.objects[self._key()] = body
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self.auths.append(self.headers["Authorization"])
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if q.get("list-type") == ["2"]:
            prefix = q.get("prefix", [""])[0]
            items = "".join(f"<Contents><Key>{k}</Key><Size>{len(v)}</Size>"
                            f"<LastModified>2027-01-12T18:00:00.000Z</LastModified></Contents>"
                            for k, v in self.objects.items() if k.startswith(prefix))
            body = (f'<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    f"{items}<IsTruncated>false</IsTruncated></ListBucketResult>").encode()
        else:
            if self._key() not in self.objects:
                self.send_response(404)
                msg = b"<Error><Code>NoSuchKey</Code></Error>"
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
                return
            body = self.objects[self._key()]
            if self.corrupt_reads:
                body = body[:-1] + bytes([body[-1] ^ 1])
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def s3(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    FakeS3.objects, FakeS3.fail_with, FakeS3.corrupt_reads, FakeS3.auths = {}, None, False, []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeS3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def clean(client):
    with SessionLocal() as db:
        db.execute(text("DELETE FROM backup_runs"))
        db.commit()
    yield


@pytest.fixture
def key(tmp_path):
    path = tmp_path / "key.txt"
    subprocess.run(["age-keygen", "-o", str(path)], check=True, capture_output=True)
    recipient = next(line.split(": ")[1] for line in path.read_text().splitlines() if "public key" in line)
    return path, recipient


def _settings(endpoint, recipient, **kw):
    return Settings(backup_s3_endpoint=endpoint, backup_s3_bucket="bucket", backup_s3_access_key_id="AKTEST",
                    backup_s3_secret_access_key=SECRET, backup_age_recipient=recipient, backup_prefix="test/", **kw)


@pytest.mark.skipif(not HAVE_TOOLS, reason="needs pg_dump, pg_restore and age")
def test_copy_is_encrypted_uploaded_and_restores(s3, clean, key, tmp_path):
    key_path, recipient = key
    s = _settings(s3, recipient)
    with SessionLocal() as db:
        assert backups.status(db, s)["stale"] is True  # set up, never succeeded
        run = backups.run_once(db, s)
        assert run.ok and run.key.startswith("test/vaundro-") and run.key.endswith(".dump.age")

        assert sorted(FakeS3.objects) == [run.key, run.key.replace(".dump.age", ".manifest.json.age")]
        stored = FakeS3.objects[run.key]
        assert stored.startswith(b"age-encryption.org/v1")      # encrypted, not a plain dump
        assert b"PGDMP" not in stored[:200]
        assert all(a.startswith("AWS4-HMAC-SHA256 Credential=AKTEST/") for a in FakeS3.auths)

        st = backups.status(db, s)
        assert st["stale"] is False and st["last_run_ok"] is True and st["last_size_bytes"] == len(stored)

        assert [c["key"] for c in backups.copies(backups.list_copies(s))] == [run.key]
        enc = tmp_path / "copy.dump.age"
        assert backups.fetch(s, run.key, str(enc)) == len(stored)

    dump = tmp_path / "copy.dump"
    subprocess.run(["age", "-d", "-i", str(key_path), "-o", str(dump), str(enc)], check=True)
    listing = subprocess.run(["pg_restore", "-l", str(dump)], check=True, capture_output=True, text=True).stdout
    assert "TABLE public users" in listing and "TABLE public backup_runs" in listing
    # restoring it is in tests/test_backup_restore.py


@pytest.mark.skipif(not HAVE_TOOLS, reason="needs pg_dump and age")
def test_failed_upload_is_recorded_without_the_secret(s3, clean, key):
    FakeS3.fail_with = 403
    s = _settings(s3, key[1])
    with SessionLocal() as db:
        with pytest.raises(backups.BackupError) as e:
            backups.run_once(db, s)
        assert "403" in str(e.value) and "AccessDenied" in str(e.value) and SECRET not in str(e.value)
        run = db.query(BackupRun).one()
        assert run.ok is False and run.finished_at and SECRET not in run.error
        st = backups.status(db, s)
        assert st["last_run_ok"] is False and "403" in st["last_error"] and st["stale"] is True


@pytest.mark.skipif(not HAVE_TOOLS, reason="needs pg_dump and age")
def test_two_servers_never_copy_at_once(s3, clean, key):
    s = _settings(s3, key[1])
    with engine.connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:k)"), {"k": backups.LOCK_KEY})
        try:
            with SessionLocal() as db, pytest.raises(backups.BackupError, match="another backup"):
                backups.run_once(db, s)
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": backups.LOCK_KEY})
    assert not FakeS3.objects


def test_stale_after_26_hours(clean):
    s = _settings("https://storage.example.com", "age1" + "q" * 58)
    with SessionLocal() as db:
        old = datetime.now(timezone.utc) - timedelta(hours=27)
        db.add(BackupRun(ok=True, key="old", bytes=10, started_at=old, finished_at=old))
        db.commit()
        assert backups.status(db, s)["stale"] is True
        assert backups._due(db, backups.last_slot(18))


def test_a_catch_up_copy_does_not_skip_the_next_daily_copy(clean):
    # 20 Dec 2026: a copy at 02:54 (catch-up after a deploy) made the 18:00 run skip, and none ran for ~39 hours.
    day = datetime(2026, 12, 20, tzinfo=timezone.utc)
    with SessionLocal() as db:
        at = day.replace(hour=2, minute=54)
        db.add(BackupRun(ok=True, key="catch-up", bytes=10, started_at=at, finished_at=at))
        db.commit()
        assert backups.last_slot(18, day.replace(hour=18, minute=0, second=1)) == day.replace(hour=18)
        assert backups.last_slot(18, day.replace(hour=10)) == day.replace(day=19, hour=18)
        assert not backups._due(db, backups.last_slot(18, day.replace(hour=10)))   # restart at 10:00: no extra copy
        assert backups._due(db, day.replace(hour=17))                              # daily run at 18:00: copies
        assert backups._due(db, backups.last_slot(18, day.replace(hour=18, minute=5)))  # restart just after 18:00


def test_healthz_backup(client, clean):
    r = client.get("/healthz/backup")
    assert r.status_code == 200
    assert r.json()["enabled"] is False and r.json()["stale"] is False


def test_password_not_on_the_command_line():
    env = backups._pg_env("postgresql+psycopg://app:s3cret@db.example:5433/vaundro?sslmode=require")
    assert env["PGPASSWORD"] == "s3cret" and env["PGHOST"] == "db.example" and env["PGPORT"] == "5433"
    assert env["PGDATABASE"] == "vaundro" and env["PGSSLMODE"] == "require"

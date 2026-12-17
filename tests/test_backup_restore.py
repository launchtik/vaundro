"""Restoring a nightly copy (app/restore.py) and the backup health checks behind the alerts.

Every test uses a throwaway key pair, the fake S3 bucket from test_backups.py and scratch databases that are
dropped afterwards. Never real storage, never a real key.
"""
import ast
import json
import os
import subprocess
import sys
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

from app import alerts, backup_store, backups, restore
from app.db import SessionLocal, engine
from app.models import BackupRun
from tests.helpers import load_sample_set
from tests.test_backups import HAVE_TOOLS, FakeS3, _settings, clean, key, s3  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parent.parent
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="needs pg_dump, pg_restore, psql and age")


@pytest.fixture
def scratch_db():
    """A new, empty database; yields its postgresql:// address and drops it afterwards."""
    name = f"vaundro_restore_{uuid.uuid4().hex[:8]}"
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield engine.url.set(drivername="postgresql", database=name).render_as_string(hide_password=False)
    finally:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def bucket_env(s3, monkeypatch):
    for k, v in {"BACKUP_S3_ENDPOINT": s3, "BACKUP_S3_BUCKET": "bucket", "BACKUP_S3_ACCESS_KEY_ID": "AKTEST",
                 "BACKUP_S3_SECRET_ACCESS_KEY": "test-secret", "BACKUP_PREFIX": "test/"}.items():
        monkeypatch.setenv(k, v)
    return s3


@pytest.fixture
def copy(client, clean, bucket_env, key):
    """Some real data (the sample interviews, a stored recording chunk), then one nightly copy in the bucket."""
    load_sample_set(client, "Backup restore study")
    with SessionLocal() as db:
        pid = db.scalar(text("SELECT id FROM projects ORDER BY created_at DESC LIMIT 1"))
        job = db.scalar(text("INSERT INTO transcription_jobs (project_id, title, filename, model) "
                             "VALUES (:p, 'call', 'call.m4a', 'test') RETURNING id"), {"p": pid})
        db.execute(text("INSERT INTO transcription_audio (job_id, seq, data) VALUES (:j, 0, :d)"),
                   {"j": job, "d": os.urandom(300_000)})
        db.commit()
        run = backups.run_once(db, _settings(bucket_env, key[1]))
    yield run
    with SessionLocal() as db:
        db.execute(text("DELETE FROM transcription_jobs WHERE id = :j"), {"j": job})
        db.commit()


def _live_tables():
    with engine.connect() as conn:
        for name, value in restore.CHECK_SETTINGS.items():
            conn.execute(text("SELECT set_config(:n, :v, false)"), {"n": name, "v": value})
        cols = conn.execute(text(restore.COLUMNS_SQL)).all()
        return restore.tables_from_rows(conn.execute(text(restore.checksum_sql(cols))).all())


# --- the whole drill -----------------------------------------------------------------------------------------------

@needs_tools
def test_latest_copy_restores_and_every_table_matches(copy, key, scratch_db, capsys):
    key_path = str(key[0])
    assert restore.main(["--latest", "--identity", key_path, "--into", scratch_db]) == 0
    out = capsys.readouterr().out
    assert "SHA-256 matches" in out and "Every table matches the copy's manifest." in out

    # The restored database holds what the live one held when the copy was made.
    env = restore.pg_env(scratch_db)
    restored = restore.database_tables(env)
    live = _live_tables()
    for table in ("transcripts", "highlights", "tags", "users", "transcription_audio", "alembic_version"):
        assert restored[table] == live[table], table
    assert restored["transcripts"]["rows"] >= 6 and restored["transcription_audio"]["rows"] >= 1
    # Generated search columns came back too (they're left out of the checksum, so check them here).
    hits = restore._psql(env, "SELECT count(*) FROM transcripts WHERE search IS NOT NULL AND search <> ''::tsvector")
    assert int(hits[0][0]) == restored["transcripts"]["rows"]


@needs_tools
def test_manifest_matches_the_dump_snapshot(copy, key):
    """The manifest is encrypted, names its copy and counts the same rows the dump holds."""
    mkey = backup_store.manifest_key(copy.key)
    assert FakeS3.objects[mkey].startswith(b"age-encryption.org/v1")
    path = Path(key[0]).with_name("m.age")
    path.write_bytes(FakeS3.objects[mkey])
    m = restore.decrypt_manifest(str(path), str(key[0]))
    assert m["dump"] == copy.key.rsplit("/", 1)[-1] and m["dump_bytes"] == copy.bytes
    assert m["tables"]["transcripts"]["rows"] == _live_tables()["transcripts"]["rows"]
    assert m["alembic_version"] and m["postgres_version"]
    assert "Backup restore study" not in json.dumps(m)  # counts and hashes only, no content


@needs_tools
def test_restore_from_downloaded_files(copy, key, scratch_db, tmp_path):
    dump = tmp_path / "vaundro.dump.age"
    dump.write_bytes(FakeS3.objects[copy.key])
    (tmp_path / "vaundro.manifest.json.age").write_bytes(FakeS3.objects[backup_store.manifest_key(copy.key)])
    report = restore.restore(str(dump), str(tmp_path / "vaundro.manifest.json.age"), str(key[0]), scratch_db,
                             say=lambda *_: None)
    assert report.ok and report.tables > 20 and report.rows > 0


@needs_tools
def test_changed_contents_are_caught(copy, key, scratch_db):
    assert restore.main(["--key", copy.key, "-i", str(key[0]), "--into", scratch_db]) == 0
    env = restore.pg_env(scratch_db)
    restore._psql(env, "UPDATE transcripts SET title = title || '!' WHERE id = (SELECT id FROM transcripts LIMIT 1)")
    restore._psql(env, "DELETE FROM highlights WHERE id = (SELECT id FROM highlights LIMIT 1)")
    path = Path(key[0]).with_name("m.age")
    path.write_bytes(FakeS3.objects[backup_store.manifest_key(copy.key)])
    found = restore.compare(restore.decrypt_manifest(str(path), str(key[0]))["tables"], restore.database_tables(env))
    assert any("transcripts: same" in p and "contents differ" in p for p in found)
    assert any(p.startswith("table highlights:") and "rows restored" in p for p in found)


# --- refusals --------------------------------------------------------------------------------------------------------

@needs_tools
def test_never_restores_over_a_database_with_tables(copy, key, capsys):
    """The live test database is not empty: the restore stops before writing anything."""
    before = _live_tables()
    live = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    assert restore.main(["--latest", "-i", str(key[0]), "--into", live]) == 2
    assert "not empty" in capsys.readouterr().err
    assert _live_tables() == before


@needs_tools
def test_damaged_copy_is_refused_before_restoring(copy, key, scratch_db, capsys):
    FakeS3.objects[copy.key] = FakeS3.objects[copy.key][:-10] + b"0123456789"
    assert restore.main(["--latest", "-i", str(key[0]), "--into", scratch_db]) == 2
    assert "doesn't match its manifest" in capsys.readouterr().err
    assert restore._psql(restore.pg_env(scratch_db), restore.TABLE_COUNT_SQL) == [["0"]]


@needs_tools
def test_wrong_key_is_refused(copy, scratch_db, tmp_path, capsys):
    other = tmp_path / "other.txt"
    subprocess.run(["age-keygen", "-o", str(other)], check=True, capture_output=True)
    assert restore.main(["--latest", "-i", str(other), "--into", scratch_db]) == 2
    assert "wrong key file" in capsys.readouterr().err


@needs_tools
def test_copy_without_manifest_needs_an_explicit_choice(copy, key, scratch_db, capsys):
    del FakeS3.objects[backup_store.manifest_key(copy.key)]
    assert restore.main(["--latest", "-i", str(key[0]), "--into", scratch_db]) == 2
    assert "no manifest" in capsys.readouterr().err
    assert restore.main(["--latest", "-i", str(key[0]), "--into", scratch_db, "--no-manifest"]) == 0
    assert "not compared" in capsys.readouterr().out


def test_bucket_settings_are_named_when_missing(monkeypatch, capsys):
    for k in ("BACKUP_S3_ENDPOINT", "BACKUP_S3_BUCKET", "BACKUP_S3_ACCESS_KEY_ID", "BACKUP_S3_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert restore.main(["--list"]) == 2
    err = capsys.readouterr().err
    assert "BACKUP_S3_ENDPOINT" in err and "--file" in err


def test_target_address_needs_a_database_name():
    with pytest.raises(backup_store.BackupError, match="name the target database"):
        restore.pg_env("postgresql://localhost")
    env = restore.pg_env("postgresql+psycopg://me:p%40ss@db.example:6543/drill?sslmode=require")
    assert (env["PGUSER"], env["PGPASSWORD"], env["PGHOST"], env["PGPORT"], env["PGDATABASE"], env["PGSSLMODE"]) == \
        ("me", "p@ss", "db.example", "6543", "drill", "require")


def test_names_and_listing():
    assert backup_store.manifest_key("p/vaundro-2027-01-12T180000Z.dump.age") == \
        "p/vaundro-2027-01-12T180000Z.manifest.json.age"
    objs = [{"key": "vaundro-b.dump.age", "size": 1, "modified": ""},
            {"key": "vaundro-b.manifest.json.age", "size": 1, "modified": ""},
            {"key": "vaundro-a.dump.age", "size": 1, "modified": ""}]
    assert [(c["key"], c["has_manifest"]) for c in backup_store.copies(objs)] == \
        [("vaundro-b.dump.age", True), ("vaundro-a.dump.age", False)]


# --- the server's own checks -----------------------------------------------------------------------------------------

@needs_tools
def test_a_copy_that_comes_back_damaged_is_a_failed_run(s3, clean, key):
    FakeS3.corrupt_reads = True
    with SessionLocal() as db:
        with pytest.raises(backups.BackupError, match="stored copy differs"):
            backups.run_once(db, _settings(s3, key[1]))
        assert db.query(BackupRun).one().ok is False


def _runs(db, *sizes):
    now = datetime.now(timezone.utc)
    for i, size in enumerate(sizes):
        t = now - timedelta(hours=len(sizes) - i)
        db.add(BackupRun(ok=True, key=f"copy-{i}", bytes=size, started_at=t, finished_at=t))
    db.commit()


def test_health_flags_a_copy_that_shrank(clean):
    s = _settings("https://storage.example.com", "age1" + "q" * 58)
    with SessionLocal() as db:
        _runs(db, 2_000_000, 900_000)
        keys = [h[0] for h in backups.health(db, s)]
        assert "backup_shrank" in keys and "backup_stale" not in keys
        db.execute(text("DELETE FROM backup_runs"))
        db.commit()
        _runs(db, 2_000_000, 1_500_000)
        assert "backup_shrank" not in [h[0] for h in backups.health(db, s)]
        db.execute(text("DELETE FROM backup_runs"))
        db.commit()
        _runs(db, 40_000, 10_000)  # tiny databases jump around; not worth an email
        assert "backup_shrank" not in [h[0] for h in backups.health(db, s)]


def test_health_flags_setup_that_cant_run(clean, monkeypatch):
    s = _settings("https://storage.example.com", "age1" + "q" * 58)
    monkeypatch.setattr(backups.shutil, "which", lambda tool: None)
    with SessionLocal() as db:
        found = {k: detail for k, _, detail in backups.health(db, s)}
    assert "pg_dump is not installed" in found["backup_setup"] and "backup_stale" in found


def test_health_is_quiet_when_backups_are_off(clean, monkeypatch):
    """Self-hosters who never set up backups get no backup email, even without pg_dump or age installed."""
    monkeypatch.setattr(backups.shutil, "which", lambda tool: None)
    with SessionLocal() as db:
        assert backups.health(db, _settings(None, None)) == []


def test_alerts_include_backup_health(clean, monkeypatch):
    s = _settings("https://storage.example.com", "age1" + "q" * 58)
    with SessionLocal() as db:
        _runs(db, 2_000_000, 500_000)
        found = {p.key for p in alerts.check(db, s, Counter())}
    assert "backup_shrank" in found


# --- runs without Vaundro installed ----------------------------------------------------------------------------------

@pytest.mark.parametrize("module", ["app/restore.py", "app/backup_store.py"])
def test_restore_script_parses_as_python_39(module):
    ast.parse((ROOT / module).read_text(), feature_version=(3, 9))


def test_restore_script_needs_only_the_standard_library():
    """python3 -m app.restore from a plain clone: nothing from Vaundro's dependencies gets imported."""
    code = ("import sys; import app.restore; "
            "bad = [m for m in ('sqlalchemy', 'pydantic', 'fastapi', 'psycopg', 'app.config', 'app.db') "
            "if m in sys.modules]; print(bad)")
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); {code}"],
                       capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "[]"

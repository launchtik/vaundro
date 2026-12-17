"""Restore a nightly encrypted copy into an empty database and prove it matches the original.

Runs on your own computer, where the private backup key lives (never on the server). Standard library only and
Python 3.9 compatible, so it works from a plain clone of the repository without installing Vaundro:

    python3 -m app.restore --latest --identity vaundro-backup-key.txt --into postgresql://localhost/vaundro_drill

Needs ``age``, ``pg_restore`` and ``psql`` (docs/backups.md says how to get them). Steps:

1. Get the copy (``<name>.dump.age``) and its manifest (``<name>.manifest.json.age``): from the bucket with the
   BACKUP_S3_* variables (``--latest`` or ``--key``), or files you downloaded yourself (``--file``).
2. Decrypt the manifest and check the copy's size and SHA-256 against it, before anything is restored.
3. Check that the target database is empty, so this can never write over a live database.
4. Decrypt the copy and pipe it straight into ``pg_restore``: the plain dump never touches the disk.
5. Count every table's rows and checksum its contents in the restored database, and compare each with the
   manifest, which the server wrote from the same database snapshot it dumped.

The checksum of a table is order-independent: the sum of a 64-bit hash of every row (generated columns left out,
as the restore recomputes them; large binary values hashed with md5 instead of turned into text).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from typing import Optional

from app.backup_store import (BackupError, Bucket, copies, manifest_key, sha256_file)

MANIFEST_FORMAT = 1

# Session settings that change how values print, fixed so the server and the restore compute the same checksums.
CHECK_SETTINGS = {"TimeZone": "UTC", "DateStyle": "ISO", "IntervalStyle": "postgres", "extra_float_digits": "1",
                  "bytea_output": "hex"}

COLUMNS_SQL = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid
WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
ORDER BY c.relname, a.attnum
"""

TABLE_COUNT_SQL = """
SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
"""


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _literal(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def checksum_sql(columns: list) -> str:
    """One query that returns (table, rows, checksum) for every table, from COLUMNS_SQL's rows."""
    tables: dict = {}
    for table, column, typ in columns:
        tables.setdefault(table, []).append(
            f"md5(t.{_ident(column)})" if typ == "bytea" else f"t.{_ident(column)}::text")
    parts = []
    for table, exprs in sorted(tables.items()):
        row = f"ROW({', '.join(exprs)})::text"
        parts.append(f"SELECT {_literal(table)} AS tbl, count(*) AS n, "
                     f"coalesce(sum(('x' || substr(md5({row}), 1, 16))::bit(64)::bigint::numeric), 0)::text AS sum "
                     f"FROM public.{_ident(table)} t")
    return "\nUNION ALL\n".join(parts) if parts else "SELECT NULL::text, 0::bigint, '0'::text WHERE false"


def tables_from_rows(rows) -> dict:
    return {str(t): {"rows": int(n), "checksum": str(s)} for t, n, s in rows}


# --- talking to the target database with psql ---------------------------------------------------------------------

def pg_env(database_url: str) -> dict:
    """libpq variables for a postgresql:// address (also postgresql+psycopg://), so the password is never on a
    command line."""
    u = urllib.parse.urlsplit(database_url)
    if not u.scheme.startswith(("postgresql", "postgres")):
        raise BackupError("the target must be a postgresql:// address")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    pairs = (("PGHOST", u.hostname), ("PGPORT", u.port),
             ("PGUSER", urllib.parse.unquote(u.username) if u.username else None),
             ("PGPASSWORD", urllib.parse.unquote(u.password) if u.password else None),
             ("PGDATABASE", urllib.parse.unquote(u.path.lstrip("/")) or None))
    for var, value in pairs:
        if value is not None:
            env[var] = str(value)
    q = urllib.parse.parse_qs(u.query)
    if q.get("sslmode"):
        env["PGSSLMODE"] = q["sslmode"][0]
    if not env.get("PGDATABASE"):
        raise BackupError("name the target database in the address, e.g. postgresql://localhost/vaundro_drill")
    return env


def _psql(env: dict, sql: str) -> list:
    opts = " ".join(f"-c {k}={v}" for k, v in CHECK_SETTINGS.items())
    env = {**env, "PGOPTIONS": (env.get("PGOPTIONS", "") + " " + opts).strip()}
    r = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-tA", "-F", "\t", "-c", sql],
                       env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise BackupError("psql failed: " + _scrub(r.stderr, env))
    return [line.split("\t") for line in r.stdout.splitlines() if line]


def _scrub(msg: str, env: dict) -> str:
    if env.get("PGPASSWORD"):
        msg = msg.replace(env["PGPASSWORD"], "[secret]")
    return msg.strip()[:500]


def database_tables(env: dict) -> dict:
    return tables_from_rows(_psql(env, checksum_sql(_psql(env, COLUMNS_SQL))))


# --- the restore --------------------------------------------------------------------------------------------------

@dataclass
class Report:
    tables: int = 0
    rows: int = 0
    problems: list = field(default_factory=list)
    alembic_version: Optional[str] = None
    created_at: Optional[str] = None

    @property
    def ok(self) -> bool:
        return not self.problems


def decrypt_manifest(path: str, identity: str) -> dict:
    r = subprocess.run(["age", "-d", "-i", identity, path], capture_output=True)
    if r.returncode != 0:
        raise BackupError("could not decrypt the manifest (wrong key file?): "
                          + r.stderr.decode("utf-8", "replace").strip()[:300])
    try:
        m = json.loads(r.stdout)
    except ValueError:
        raise BackupError("the manifest is not valid JSON") from None
    if m.get("format") != MANIFEST_FORMAT or not isinstance(m.get("tables"), dict):
        raise BackupError(f"unknown manifest format {m.get('format')!r}")
    return m


def compare(expected: dict, actual: dict) -> list:
    out = []
    for table in sorted(set(expected) | set(actual)):
        e, a = expected.get(table), actual.get(table)
        if a is None:
            out.append(f"table {table} is missing after the restore")
        elif e is None:
            out.append(f"table {table} is in the restored database but not in the manifest")
        elif e["rows"] != a["rows"]:
            out.append(f"table {table}: {a['rows']} rows restored, the copy had {e['rows']}")
        elif e["checksum"] != a["checksum"]:
            out.append(f"table {table}: same {a['rows']} rows, but their contents differ")
    return out


def check_tools(names=("age", "pg_restore", "psql")) -> None:
    missing = [t for t in names if shutil.which(t) is None]
    if missing:
        raise BackupError("install " + ", ".join(missing) + " first (docs/backups.md, Restore drill)")


def restore(dump_path: str, manifest_path: Optional[str], identity: str, target_url: str,
            say=print) -> Report:
    """Restore one copy into the empty database at target_url and compare it with its manifest."""
    check_tools()
    if not os.path.isfile(identity):
        raise BackupError(f"key file {identity} not found")
    env = pg_env(target_url)
    report = Report()

    manifest = None
    if manifest_path:
        manifest = decrypt_manifest(manifest_path, identity)
        report.created_at = manifest.get("created_at")
        size, digest = os.path.getsize(dump_path), sha256_file(dump_path)
        if size != manifest.get("dump_bytes") or digest != manifest.get("dump_sha256"):
            raise BackupError("the copy doesn't match its manifest (size or SHA-256 differs): it is damaged or "
                              "belongs to another manifest. Nothing was restored.")
        say(f"Copy checked against its manifest ({size} bytes, SHA-256 matches).")

    n = int(_psql(env, TABLE_COUNT_SQL)[0][0])
    if n:
        raise BackupError(f"the target database {env['PGDATABASE']} is not empty ({n} tables, views or sequences). "
                          "Restore only into a new, empty database. Nothing was restored.")

    say(f"Restoring into {env['PGDATABASE']} on {env.get('PGHOST', 'localhost')}...")
    dec = subprocess.Popen(["age", "-d", "-i", identity, dump_path], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    res = subprocess.Popen(["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "-d", env["PGDATABASE"]],
                           stdin=dec.stdout, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    dec.stdout.close()  # pg_restore owns the pipe now
    _, res_err = res.communicate()
    dec_err = dec.stderr.read()
    dec.wait()
    if dec.returncode != 0:
        raise BackupError("could not decrypt the copy (wrong key file?): "
                          + dec_err.decode("utf-8", "replace").strip()[:300])
    if res.returncode != 0:
        raise BackupError("pg_restore failed: " + _scrub(res_err.decode("utf-8", "replace"), env))

    actual = database_tables(env)
    report.tables, report.rows = len(actual), sum(t["rows"] for t in actual.values())
    version = _psql(env, "SELECT version_num FROM alembic_version") if "alembic_version" in actual else []
    report.alembic_version = version[0][0] if version else None
    if not report.alembic_version:
        report.problems.append("no alembic_version row: this doesn't look like a Vaundro database")
    if manifest is None:
        say("No manifest given, so the contents were not compared with the original.")
        return report
    if manifest.get("alembic_version") != report.alembic_version:
        report.problems.append(f"database version {report.alembic_version}, the copy says "
                               f"{manifest.get('alembic_version')}")
    report.problems += compare(manifest["tables"], actual)
    return report


# --- command line ---------------------------------------------------------------------------------------------------

def _get_from_bucket(args, workdir: str, say) -> tuple:
    bucket = Bucket.from_env()
    found = copies(bucket.list())
    if args.key:
        pick = next((c for c in found if c["key"] == args.key), None)
        if pick is None:
            raise BackupError(f"{args.key} is not in the bucket (see --list)")
    elif found:
        pick = found[0]
    else:
        raise BackupError("the bucket has no copies yet")
    dump = os.path.join(workdir, pick["key"].rsplit("/", 1)[-1])
    say(f"Downloading {pick['key']} ({pick['size']} bytes, encrypted)...")
    bucket.fetch(pick["key"], dump)
    manifest = None
    if pick["has_manifest"]:
        manifest = dump[: -len(".dump.age")] + ".manifest.json.age"
        bucket.fetch(manifest_key(pick["key"]), manifest)
    return dump, manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m app.restore",
                                 description="Restore a nightly encrypted Vaundro copy into an empty database "
                                             "and check it against its manifest (docs/backups.md).")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--latest", action="store_true", help="the newest copy in the bucket (needs BACKUP_S3_*)")
    src.add_argument("--key", help="this copy in the bucket (needs BACKUP_S3_*)")
    src.add_argument("--file", help="a copy you downloaded yourself (<name>.dump.age)")
    src.add_argument("--list", action="store_true", help="list the copies in the bucket and stop")
    ap.add_argument("--manifest", help="with --file: its <name>.manifest.json.age (default: next to the file)")
    ap.add_argument("--no-manifest", action="store_true", help="restore without comparing (not recommended)")
    ap.add_argument("--identity", "-i", help="your private key file from age-keygen")
    ap.add_argument("--into", help="address of an EMPTY database, e.g. postgresql://localhost/vaundro_drill")
    args = ap.parse_args(argv)

    try:
        if args.list:
            for c in copies(Bucket.from_env().list()):
                print(c["modified"], c["size"], c["key"], "" if c["has_manifest"] else "(no manifest)", sep="\t")
            return 0
        if not args.identity or not args.into:
            ap.error("--identity and --into are needed to restore")
        with tempfile.TemporaryDirectory(prefix="vaundro-restore-") as tmp:
            if args.file:
                dump, manifest = args.file, args.manifest
                if manifest is None and args.file.endswith(".dump.age"):
                    guess = args.file[: -len(".dump.age")] + ".manifest.json.age"
                    manifest = guess if os.path.exists(guess) else None
            else:
                dump, manifest = _get_from_bucket(args, tmp, print)
            if manifest is None and not args.no_manifest:
                raise BackupError("no manifest for this copy, so the restore can't be checked. Pass --manifest, "
                                  "or --no-manifest to restore anyway.")
            report = restore(dump, None if args.no_manifest else manifest, args.identity, args.into)
    except BackupError as e:
        print(f"Restore failed: {e}", file=sys.stderr)
        return 2

    print(f"Restored {report.tables} tables, {report.rows} rows, database version {report.alembic_version}"
          + (f", copy made {report.created_at}" if report.created_at else "") + ".")
    if report.ok:
        if manifest and not args.no_manifest:
            print("Every table matches the copy's manifest.")
        return 0
    print("PROBLEMS:", *report.problems, sep="\n  ", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

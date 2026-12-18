"""Admin commands for self-hosters (run where the app's DATABASE_URL is set).

    vaundro create-user EMAIL [--name NAME]          # asks for a password
    vaundro reset-password EMAIL                     # asks for a new password, logs out everywhere
    vaundro reset-2fa EMAIL                          # turns off two-factor sign-in (lost phone and codes)
    vaundro add-member WORKSPACE_SLUG EMAIL [--role owner|editor|viewer]
    vaundro create-token EMAIL [--name NAME] [--scope read|write]   # prints a token once
    vaundro list-users
    vaundro audit [--workspace SLUG] [--limit N]    # the audit log, newest first
    vaundro prune-logs [--days N]                   # delete audit/access log entries older than N days (min 365)
    vaundro railway-audit copy|status|list [--limit N]   # Railway's audit log copies (RAILWAY_AUDIT_TOKEN)
    vaundro error-reports test                       # send one test error report (SENTRY_DSN)
    vaundro transcribe worker                        # transcribe uploaded recordings (TRANSCRIBE=worker)
    vaundro transcribe download [--model NAME]       # fetch the speech model files ahead of time
    vaundro transcribe file RECORDING [--speakers N] # transcribe one file and print it (a quick test)

In Docker: docker compose exec api vaundro reset-password you@example.com
(``python -m app.cli`` works too.)
"""
import argparse
import getpass
import sys

from sqlalchemy import delete, func, select

from app import alerts, audit, auth, backups, error_reports, railway_audit, two_factor
from app.db import SessionLocal
from app.models import AuditEvent, BackupRun, RailwayAuditEvent, RailwayAuditRun, TranscriptView, User, Workspace

CLI = "command line"  # actor_email for changes made with these commands
LOG_RETENTION_DAYS = 365  # minimum; the privacy policy says logs are kept at least a year, then deleted


def _password(prompt: str = "Password: ") -> str:
    if not sys.stdin.isatty():  # piped: read one line (for scripts)
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass(prompt)
    if getpass.getpass("Again: ") != first:
        sys.exit("Passwords don't match.")
    return first


def _user(db, email: str) -> User:
    user = db.scalar(select(User).where(User.email == auth.normalize_email(email)))
    if user is None:
        sys.exit(f"No account for {email}.")
    return user


def main(argv: list[str] | None = None) -> None:
    rest = sys.argv[1:] if argv is None else argv
    if rest[:2] == ["backup", "restore"]:  # its own options; also runs without Vaundro installed (app/restore.py)
        from app import restore
        sys.exit(restore.main(rest[2:]))
    ap = argparse.ArgumentParser(prog="vaundro", description="Vaundro admin commands")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user")
    c.add_argument("email")
    c.add_argument("--name")
    r = sub.add_parser("reset-password")
    r.add_argument("email")
    r2 = sub.add_parser("reset-2fa")
    r2.add_argument("email")
    m = sub.add_parser("add-member")
    m.add_argument("workspace")
    m.add_argument("email")
    m.add_argument("--role", default="editor", choices=auth.ROLES)
    t = sub.add_parser("create-token")
    t.add_argument("email")
    t.add_argument("--name", default="CLI token")
    t.add_argument("--scope", default="read", choices=("read", "write"))
    sub.add_parser("list-users")
    a = sub.add_parser("audit", help="show the audit log, newest first")
    a.add_argument("--workspace", help="only this workspace (slug), plus its members' sign-ins")
    a.add_argument("--limit", type=int, default=50)
    pl = sub.add_parser("prune-logs", help="delete audit and transcript access log entries past retention")
    pl.add_argument("--days", type=int, default=LOG_RETENTION_DAYS,
                    help=f"keep this many days (at least {LOG_RETENTION_DAYS}; the database refuses less)")
    ra = sub.add_parser("railway-audit", help="copies of Railway's audit log (who opened the server or database)")
    ra.add_argument("action", choices=("copy", "status", "list"))
    ra.add_argument("--limit", type=int, default=50)
    bk = sub.add_parser("backup", help="encrypted off-site copies of the database (docs/backups.md)")
    bk.add_argument("action", choices=("run", "status", "list", "fetch", "restore", "drill-done"),
                    help="restore: see `vaundro backup restore --help` (same as python3 -m app.restore); "
                         "drill-done: note that a restore drill was done today (shown on /ops)")
    bk.add_argument("key", nargs="?", help="copy to download, for 'fetch' (from 'list'); for 'drill-done', "
                                           "the copy you restored (optional)")
    bk.add_argument("-o", "--output", help="file to write, for 'fetch' (default: the copy's name)")
    ob = sub.add_parser("onboarding", help="how far each workspace got through the first-run steps (docs/analytics.md)")
    ob.add_argument("--days", type=int, help="only workspaces made in the last N days")
    ob.add_argument("--limit", type=int, default=50, help="workspaces to list, newest first")
    al = sub.add_parser("alerts", help="email alerts to ALERT_EMAIL (docs/alerts.md)")
    al.add_argument("action", choices=("test", "check"))
    er = sub.add_parser("error-reports", help="error reports to Sentry (SENTRY_DSN, docs/error-reports.md)")
    er.add_argument("action", choices=("test",))
    tr = sub.add_parser("transcribe", help="speech-to-text on this server (docs/transcription.md)")
    tr.add_argument("action", choices=("worker", "download", "file"))
    tr.add_argument("path", nargs="?", help="recording, for 'file'")
    tr.add_argument("--model", help="speech model (default: TRANSCRIBE_MODEL)")
    tr.add_argument("--speakers", type=int, help="number of speakers, for 'file' (default: work it out)")
    tr.add_argument("--language", default="", help="language code, for 'file' with Whisper (default: detect)")
    mn = sub.add_parser("meaning", help="search by meaning (docs/search-by-meaning.md)")
    mn.add_argument("action", choices=("status", "setup", "index", "download"),
                    help="status; setup after installing pgvector; index everything waiting now; "
                         "download the built-in model")
    args = ap.parse_args(argv)
    if args.cmd == "transcribe":
        return _transcribe(args)
    if args.cmd == "meaning" and args.action == "download":
        return _meaning_download()
    if args.cmd == "error-reports":
        if not error_reports.send_test("cli"):
            sys.exit("Error reports are off: set SENTRY_DSN (docs/error-reports.md).")
        print(f"Sent a test error report to Sentry (environment {error_reports.environment()}). "
              "It shows under Issues as \"RuntimeError: Vaundro test error report\".")
        return

    with SessionLocal() as db:
        if args.cmd == "create-user":
            first = auth.user_count(db) == 0
            try:
                user = auth.create_user(db, args.email, _password(), args.name)
            except ValueError as e:
                sys.exit(str(e))
            adopted = auth.adopt_orphan_workspaces(db, user) if first else 0
            audit.record(db, "account.created", actor_email=CLI, target=user.email, via="command line")
            db.commit()
            print(f"Created {user.email}." + (f" Owner of {adopted} existing workspace(s)." if adopted else ""))
        elif args.cmd == "reset-password":
            user = _user(db, args.email)
            pw = _password("New password: ")
            if problem := auth.password_problem(pw):
                sys.exit(problem)
            user.password_hash = auth.hash_password(pw)
            auth.end_all_sessions(db, user.id)
            auth.end_tokens(db, user.id)
            audit.record(db, "account.password_reset", actor_email=CLI, target=user.email, via="command line")
            db.commit()
            print(f"Password reset for {user.email}; their sessions were ended and API tokens revoked.")
        elif args.cmd == "reset-2fa":
            user = _user(db, args.email)
            if not two_factor.is_on(user):
                print(f"Two-factor sign-in is not on for {user.email}. Nothing changed.")
            else:
                two_factor.turn_off(db, user)
                auth.end_all_sessions(db, user.id)
                audit.record(db, "account.2fa_reset", actor_email=CLI, target=user.email, via="command line")
                db.commit()
                print(f"Two-factor sign-in is off for {user.email}; their sessions were ended. "
                      "They log in with their password and can turn it on again on their account page.")
        elif args.cmd == "add-member":
            ws = db.scalar(select(Workspace).where(Workspace.slug == args.workspace))
            if ws is None:
                sys.exit(f"No workspace with slug {args.workspace!r}.")
            user = _user(db, args.email)
            before = auth.member_role(db, user, ws.id)
            now = auth.add_member(db, ws.id, user.id, args.role).role  # never lowers an existing role
            if before is None:
                audit.record(db, "member.added", actor_email=CLI, workspace_id=ws.id, target=user.email, role=now,
                             via="command line")
                msg = f"Added {user.email} to {ws.name} as {now}."
            elif now != before:
                audit.record(db, "member.role_changed", actor_email=CLI, workspace_id=ws.id, target=user.email,
                             old_role=before, new_role=now, via="command line")
                msg = f"{user.email} is now {now} in {ws.name} (was {before})."
            else:
                msg = f"{user.email} is already in {ws.name} as {now}. Nothing changed."
                if now != args.role:
                    msg += (" add-member never lowers a role; an owner can change it on the workspace's "
                            "Members page.")
            db.commit()
            print(msg)
        elif args.cmd == "create-token":
            user = _user(db, args.email)
            tok, raw = auth.create_token(db, user, args.name, args.scope)
            audit.record(db, "token.created", actor_email=CLI, target=tok.name, scope=tok.scope, prefix=tok.prefix,
                         token_owner=user.email, via="command line")
            db.commit()
            print(raw)
            print(f"({tok.scope} token “{tok.name}” for {user.email}; shown once)", file=sys.stderr)
        elif args.cmd == "audit":
            if args.workspace:
                ws = db.scalar(select(Workspace).where(Workspace.slug == args.workspace))
                if ws is None:
                    sys.exit(f"No workspace with slug {args.workspace!r}.")
                events = audit.for_workspace(db, ws.id, limit=args.limit)
            else:
                events = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(args.limit)).all()
            for e in events:
                print(e.created_at.isoformat(timespec="seconds"), e.action, e.actor_email or "-", e.target or "-",
                      e.ip or "-", " ".join(f"{k}={v}" for k, v in e.details.items()), sep="\t")
        elif args.cmd == "prune-logs":
            if args.days < LOG_RETENTION_DAYS:
                sys.exit(f"Logs are kept for at least {LOG_RETENTION_DAYS} days.")
            # one extra day so rows right at the edge never trip the database's one-year guard
            cutoff = func.now() - func.make_interval(0, 0, 0, args.days + 1)
            n_audit = db.execute(delete(AuditEvent).where(AuditEvent.created_at < cutoff)).rowcount
            n_views = db.execute(delete(TranscriptView).where(TranscriptView.created_at < cutoff)).rowcount
            n_railway = db.execute(delete(RailwayAuditEvent).where(RailwayAuditEvent.created_at < cutoff)).rowcount
            db.execute(delete(RailwayAuditRun).where(RailwayAuditRun.started_at < func.now() - func.make_interval(0, 0, 0, 90)))
            db.execute(delete(BackupRun).where(BackupRun.started_at < func.now() - func.make_interval(0, 0, 0, 90)))
            db.commit()
            print(f"Deleted {n_audit} audit log and {n_views} transcript access log entries older than {args.days} days.")
            if n_railway:
                print(f"Deleted {n_railway} copied Railway audit log entries older than {args.days} days.")
        elif args.cmd == "railway-audit":
            if args.action == "copy":
                try:
                    run = railway_audit.copy_once(db)
                except railway_audit.RailwayAuditError as e:
                    sys.exit(f"Copy failed: {e}")
                print(f"Read {run.fetched} entries from Railway, {run.added} new.")
            elif args.action == "status":
                for k, v in railway_audit.status(db).items():
                    print(k, v, sep="\t")
            else:
                rows = db.scalars(select(RailwayAuditEvent).order_by(RailwayAuditEvent.created_at.desc())
                                  .limit(args.limit))
                for e in rows:
                    who = (e.context.get("user") or {}).get("email") or "-"
                    print(e.created_at.isoformat(timespec="seconds"), e.event_type, who,
                          e.payload.get("targetKind") or e.payload.get("name") or "-",
                          e.payload.get("sourceIp") or "-", sep="\t")
        elif args.cmd == "alerts":
            if not alerts.enabled():
                sys.exit("Alerts are off: set ALERT_EMAIL and set up email (docs/alerts.md).")
            if args.action == "test":
                if not alerts.send_test():
                    sys.exit("Could not send the test alert: see the warning above and docs/email.md.")
                print("Sent a test alert to ALERT_EMAIL.")
            else:
                found = alerts.run_once(db)
                print("\n".join(f"{p.key}\t{p.title}" for p in found) or "No problems found.")
        elif args.cmd == "backup":
            _backup(db, args)
        elif args.cmd == "onboarding":
            _onboarding(db, args)
        elif args.cmd == "meaning":
            _meaning(db, args)
        elif args.cmd == "list-users":
            for u in db.scalars(select(User).order_by(User.created_at)):
                print(u.email, u.name or "", sep="\t")


def _meaning_download() -> None:
    from app import meaning
    if not meaning.model_installed():
        sys.exit("The built-in model needs the `meaning` extra: pip install '.[meaning]'")
    meaning.BuiltIn().query("a first search")
    print(f"{meaning.BUILT_IN_ID} is ready in {meaning.model_dir()}")


def _meaning(db, args) -> None:
    from app import meaning
    from app.models import Workspace
    if args.action == "setup":
        print(meaning.setup(db))
        return
    if args.action == "status":
        for k, v in meaning.server_status(db).items():
            print(f"{k}\t{v}")
        for ws in db.scalars(select(Workspace).order_by(Workspace.created_at)):
            st = meaning.status(db, ws)
            print(ws.slug, ws.meaning_search, st.state, f"{st.indexed}/{st.total}", st.message, sep="\t")
        return
    if args.action == "index":
        total = 0
        while n := meaning.index_due(db):
            total += n
            print(f"{total} interviews and highlights prepared", flush=True)
        print(f"Done: {total} prepared.")


def _onboarding(db, args) -> None:
    from datetime import datetime, timedelta, timezone

    from app import onboarding
    since = datetime.now(timezone.utc) - timedelta(days=args.days) if args.days else None
    f = onboarding.funnel(db, since)
    n = f["workspaces"]
    print(f"{n} workspace{'s' if n != 1 else ''}" + (f" made in the last {args.days} days" if args.days else ""))
    for col, label in onboarding.STEPS + [("sample_opened_at", "Opened the sample project")]:
        print(f"  {label:<28}{f[col]:>6}" + (f"  {round(100 * f[col] / n)}%" if n else ""))
    print()

    def day(v):
        return v.strftime("%Y-%m-%d %H:%M") if v else "-"
    print("made", "workspace", "steps", *[c.removesuffix("_at") for c, _ in onboarding.STEPS], "sample", sep="\t")
    for w, o in onboarding.rows(db, since)[:args.limit]:
        print(day(w.created_at), w.slug, f"{onboarding.step_reached(o)}/4",
              *[day(getattr(o, c) if o else None) for c, _ in onboarding.STEPS],
              day(o.sample_opened_at if o else None), sep="\t")


def _backup(db, args) -> None:
    from app.config import get_settings
    settings = get_settings()
    try:
        if args.action == "run":
            run = backups.run_once(db, settings)
            print(f"Uploaded {run.key} ({run.bytes} bytes).")
        elif args.action == "status":
            for k, v in backups.status(db, settings).items():
                print(k, v, sep="\t")
            for p in backups.problems(settings):
                print("problem", p, sep="\t")
        elif args.action == "drill-done":
            from app import ops
            d = ops.record_drill(db, "vaundro CLI", args.key)
            audit.record(db, "operator.restore_drill_recorded", actor_email="vaundro CLI", target=d.copy_key)
            db.commit()
            print(f"Restore drill recorded for {d.done_at:%Y-%m-%d}.")
        elif args.action == "list":
            if not backups.enabled(settings):
                sys.exit("Backups aren't set up: see docs/backups.md.")
            for c in backups.copies(backups.list_copies(settings)):
                print(c["modified"], c["size"], c["key"], "" if c["has_manifest"] else "(no manifest)", sep="\t")
        else:
            if not args.key:
                sys.exit("Name the copy to fetch: vaundro backup fetch KEY (see vaundro backup list).")
            out = args.output or args.key.rsplit("/", 1)[-1]
            n = backups.fetch(settings, args.key, out)
            print(f"Wrote {out} ({n} bytes, still encrypted).")
            if args.key.endswith(backups.DUMP_SUFFIX) and not args.output:
                mout = backups.manifest_key(args.key).rsplit("/", 1)[-1]
                try:
                    backups.fetch(settings, backups.manifest_key(args.key), mout)
                    print(f"Wrote {mout} (its manifest, encrypted).")
                except backups.BackupError:
                    print("No manifest for this copy.")
            print("Restore and check it: vaundro backup restore --file ... (docs/backups.md).")
    except backups.BackupError as e:
        sys.exit(f"Backup {args.action} failed: {e}")


def _transcribe(args) -> None:
    import logging
    import signal
    import threading

    from app.config import get_settings
    from app.transcription import jobs, models as mdl

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    model = args.model or s.transcribe_model
    if model not in mdl.MODELS or mdl.MODELS[model].kind == "file":
        sys.exit(f"Unknown speech model {model!r}. Choose one of: " +
                 ", ".join(k for k, v in mdl.MODELS.items() if v.kind != "file"))
    if args.action == "download":
        needed = [model, "silero-vad"] + (["pyannote-seg-3.0", "speaker-embedding"] if s.transcribe_speakers else [])
        for name in needed:
            print(f"{name}: {mdl.ensure_model(name, jobs.model_dir())}")
        return
    try:
        jobs.check_installed()
    except RuntimeError as e:
        sys.exit(str(e))
    if args.action == "file":
        if not args.path:
            sys.exit("Give the recording: vaundro transcribe file interview.m4a")
        from app.transcription import engine
        from app.transcription.build import to_parsed
        tr = engine.Transcriber(model, jobs.model_dir(), threads=s.transcribe_threads,
                                diarize=s.transcribe_speakers, language=args.language)
        try:
            audio = engine.decode_audio(args.path, s.transcribe_max_minutes * 60)
        except engine.TranscriptionError as e:
            sys.exit(str(e))
        result = tr.transcribe(audio, num_speakers=args.speakers)
        print(to_parsed(result.parts).body)
        return
    if jobs.mode() != "worker":
        print("Note: TRANSCRIBE is not 'worker'; the web app won't accept recordings unless it is "
              "'worker' (or 'app') there.", file=sys.stderr)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    alerts.start_background()  # ALERT_WATCH_URL here can watch the web app from this separate service
    error_reports.init("transcribe")  # only when SENTRY_DSN is set (docs/error-reports.md)
    jobs.Worker().run_forever(stop)


if __name__ == "__main__":
    main()

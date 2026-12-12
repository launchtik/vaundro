"""Admin commands for self-hosters (run where the app's DATABASE_URL is set).

    vaundro create-user EMAIL [--name NAME]          # asks for a password
    vaundro reset-password EMAIL                     # asks for a new password, logs out everywhere
    vaundro add-member WORKSPACE_SLUG EMAIL [--role owner|editor|viewer]
    vaundro create-token EMAIL [--name NAME] [--scope read|write]   # prints a token once
    vaundro list-users
    vaundro audit [--workspace SLUG] [--limit N]    # the audit log, newest first
    vaundro prune-logs [--days N]                   # delete audit/access log entries older than N days (min 365)
    vaundro railway-audit copy|status|list [--limit N]   # Railway's audit log copies (RAILWAY_AUDIT_TOKEN)

In Docker: docker compose exec api vaundro reset-password you@example.com
(``python -m app.cli`` works too.)
"""
import argparse
import getpass
import sys

from sqlalchemy import delete, func, select

from app import audit, auth, railway_audit
from app.db import SessionLocal
from app.models import AuditEvent, RailwayAuditEvent, RailwayAuditRun, TranscriptView, User, Workspace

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
    ap = argparse.ArgumentParser(prog="vaundro", description="Vaundro admin commands")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user")
    c.add_argument("email")
    c.add_argument("--name")
    r = sub.add_parser("reset-password")
    r.add_argument("email")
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
    args = ap.parse_args(argv)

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
            audit.record(db, "account.password_reset", actor_email=CLI, target=user.email, via="command line")
            db.commit()
            print(f"Password reset for {user.email}; their sessions were ended.")
        elif args.cmd == "add-member":
            ws = db.scalar(select(Workspace).where(Workspace.slug == args.workspace))
            if ws is None:
                sys.exit(f"No workspace with slug {args.workspace!r}.")
            user = _user(db, args.email)
            auth.add_member(db, ws.id, user.id, args.role)
            audit.record(db, "member.added", actor_email=CLI, workspace_id=ws.id, target=user.email, role=args.role,
                         via="command line")
            db.commit()
            print(f"{user.email} is in {ws.name} as {auth.role_in(db, user, ws.id)}.")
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
        elif args.cmd == "list-users":
            for u in db.scalars(select(User).order_by(User.created_at)):
                print(u.email, u.name or "", sep="\t")


if __name__ == "__main__":
    main()

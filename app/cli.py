"""Admin commands for self-hosters (run where the app's DATABASE_URL is set).

    vaundro create-user EMAIL [--name NAME]          # asks for a password
    vaundro reset-password EMAIL                     # asks for a new password, logs out everywhere
    vaundro add-member WORKSPACE_SLUG EMAIL [--role owner|editor|viewer]
    vaundro create-token EMAIL [--name NAME] [--scope read|write]   # prints a token once
    vaundro list-users

In Docker: docker compose exec api vaundro reset-password you@example.com
(``python -m app.cli`` works too.)
"""
import argparse
import getpass
import sys

from sqlalchemy import select

from app import auth
from app.db import SessionLocal
from app.models import User, Workspace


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
    args = ap.parse_args(argv)

    with SessionLocal() as db:
        if args.cmd == "create-user":
            first = auth.user_count(db) == 0
            try:
                user = auth.create_user(db, args.email, _password(), args.name)
            except ValueError as e:
                sys.exit(str(e))
            adopted = auth.adopt_orphan_workspaces(db, user) if first else 0
            db.commit()
            print(f"Created {user.email}." + (f" Owner of {adopted} existing workspace(s)." if adopted else ""))
        elif args.cmd == "reset-password":
            user = _user(db, args.email)
            pw = _password("New password: ")
            if problem := auth.password_problem(pw):
                sys.exit(problem)
            user.password_hash = auth.hash_password(pw)
            auth.end_all_sessions(db, user.id)
            db.commit()
            print(f"Password reset for {user.email}; their sessions were ended.")
        elif args.cmd == "add-member":
            ws = db.scalar(select(Workspace).where(Workspace.slug == args.workspace))
            if ws is None:
                sys.exit(f"No workspace with slug {args.workspace!r}.")
            user = _user(db, args.email)
            auth.add_member(db, ws.id, user.id, args.role)
            db.commit()
            print(f"{user.email} is in {ws.name} as {auth.role_in(db, user, ws.id)}.")
        elif args.cmd == "create-token":
            user = _user(db, args.email)
            tok, raw = auth.create_token(db, user, args.name, args.scope)
            print(raw)
            print(f"({tok.scope} token “{tok.name}” for {user.email}; shown once)", file=sys.stderr)
        elif args.cmd == "list-users":
            for u in db.scalars(select(User).order_by(User.created_at)):
                print(u.email, u.name or "", sep="\t")


if __name__ == "__main__":
    main()

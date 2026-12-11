"""Load the sample interview set into a demo workspace.

    python -m app.demo                      # uses examples/sample-interviews
    python -m app.demo path/to/folder       # any folder of transcripts (+ an optional highlights CSV)
    python -m app.demo --owner you@example.com   # make that account owner of the demo workspace

Without --owner: if the server has exactly one account, it owns the demo workspace;
with no accounts yet, whoever creates the first account at /setup becomes its owner.

Transcripts are uploaded first, then any *.csv is imported as a Dovetail
highlights export, so the quotes land in their transcripts.
"""
import argparse
from pathlib import Path

from sqlalchemy import select

from app import auth, services
from app.db import SessionLocal
from app.importers.dovetail_csv import import_dovetail_csv
from app.importers.transcripts import SUPPORTED_EXTENSIONS
from app.models import Project, User, Workspace

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "examples" / "sample-interviews"


def load(folder: Path, workspace_name: str = "Demo team", project_name: str = "Invoicing onboarding study",
         owner: str | None = None) -> Project:
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == "demo"))
        if ws is None:
            ws = Workspace(name=workspace_name, slug="demo")
            db.add(ws)
            db.commit()
        user = None
        if owner:
            user = db.scalar(select(User).where(User.email == auth.normalize_email(owner)))
            if user is None:
                raise SystemExit(f"No account for {owner}. Create it first (vaundro create-user).")
        elif auth.user_count(db) == 1:  # the usual self-host case: one account, make it the owner
            user = db.scalar(select(User))
        if user is not None:
            auth.add_member(db, ws.id, user.id, "owner")
            db.commit()
        elif auth.user_count(db) > 1:
            print("Note: no --owner given, so nobody can see the demo workspace yet. "
                  "Run again with --owner you@example.com.")
        project = Project(workspace_id=ws.id, name=project_name,
                          description="Sample interviews with small-business owners about invoicing (made-up data).")
        db.add(project)
        db.commit()
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() in SUPPORTED_EXTENSIONS and f.name.lower() != "readme.md":
                t, fmt = services.transcript_from_upload(db, project, f.name, f.read_bytes())
                print(f"  transcript  {f.name:40} {fmt}")
        for f in sorted(folder.glob("*.csv")):
            r = import_dovetail_csv(db, project, f.read_bytes())
            print(f"  highlights  {f.name:40} {r.created} added, {r.linked_to_transcript} placed in transcripts")
        return project


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Load sample interviews into a demo workspace")
    ap.add_argument("folder", nargs="?", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--owner", help="email of an existing account to make owner of the demo workspace")
    args = ap.parse_args()
    p = load(args.folder, owner=args.owner)
    print(f"Done. Open http://localhost:8000/p/{p.id}")

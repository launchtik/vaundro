"""Load the sample interview set into a demo workspace.

    python -m app.demo                      # uses examples/sample-interviews
    python -m app.demo path/to/folder       # any folder of transcripts (+ an optional highlights CSV)

Transcripts are uploaded first, then any *.csv is imported as a Dovetail
highlights export, so the quotes land in their transcripts.
"""
import sys
from pathlib import Path

from sqlalchemy import select

from app import services
from app.db import SessionLocal
from app.importers.dovetail_csv import import_dovetail_csv
from app.importers.transcripts import SUPPORTED_EXTENSIONS
from app.models import Project, Workspace

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "examples" / "sample-interviews"


def load(folder: Path, workspace_name: str = "Demo team", project_name: str = "Invoicing onboarding study") -> Project:
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == "demo"))
        if ws is None:
            ws = Workspace(name=workspace_name, slug="demo")
            db.add(ws)
            db.commit()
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
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR
    p = load(folder)
    print(f"Done. Open http://localhost:8000/p/{p.id}")

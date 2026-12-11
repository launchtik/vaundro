import io
import itertools

_n = itertools.count()


def make_project(client, name="Study"):
    slug = f"ws-{next(_n)}"
    ws = client.post("/api/v1/workspaces", json={"name": slug, "slug": slug}).json()
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": name}).json()
    return ws, proj


def make_docx(paragraphs: list[str]) -> bytes:
    from docx import Document
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def load_sample_set(client, name="Invoicing onboarding study"):
    """Upload the six sample interviews and import the Dovetail highlights CSV into a new project."""
    from pathlib import Path

    sample = Path(__file__).resolve().parent.parent / "examples" / "sample-interviews"
    ws, proj = make_project(client, name)
    files = [("files", (f.name, f.read_bytes(), "application/octet-stream"))
             for f in sorted(sample.iterdir()) if f.suffix in {".vtt", ".srt", ".txt", ".docx", ".md"} and f.name != "README.md"]
    res = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload-batch", files=files).json()
    assert all(r["ok"] for r in res), res
    client.post(f"/api/v1/projects/{proj['id']}/imports/dovetail-csv",
                files={"file": ("dovetail-highlights.csv", (sample / "dovetail-highlights.csv").read_bytes())})
    return ws, proj


def signed_in_client(app, email=None, password="another long password"):
    """Create an account directly in the database and return a TestClient logged in as it."""
    from fastapi.testclient import TestClient

    from app import auth
    from app.db import SessionLocal

    email = email or f"user{next(_n)}@example.com"
    with SessionLocal() as db:
        auth.create_user(db, email, password, email.split("@")[0])
        db.commit()
    c = TestClient(app, headers={"origin": "http://testserver"})
    r = c.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert r.status_code == 303, r.text
    c.email = email
    return c


def api_token(email, scope="read", name="test"):
    from sqlalchemy import select

    from app import auth
    from app.db import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        return auth.create_token(db, user, name, scope)[1]

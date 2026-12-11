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

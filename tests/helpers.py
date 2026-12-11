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

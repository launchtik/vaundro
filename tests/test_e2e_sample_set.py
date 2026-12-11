"""End to end: load the sample interview set through the API the way a user would,
import the Dovetail CSV, tag, search, and check the numbers add up."""
from pathlib import Path

from tests.helpers import make_project

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample-interviews"


def test_sample_set_end_to_end(client):
    ws, proj = make_project(client, "Invoicing onboarding study")
    pid, wid = proj["id"], ws["id"]

    files = [("files", (f.name, f.read_bytes(), "application/octet-stream"))
             for f in sorted(SAMPLE.iterdir()) if f.suffix in {".vtt", ".srt", ".txt", ".docx", ".md"} and f.name != "README.md"]
    res = client.post(f"/api/v1/projects/{pid}/transcripts/upload-batch", files=files).json()
    assert all(r["ok"] for r in res), res
    fmts = {r["filename"]: r["format"] for r in res}
    assert fmts == {
        "01-hana-kim-bakery.vtt": "vtt", "02-marco-rossi-designer.srt": "srt",
        "03-aisha-bello-accountant.txt": "text+speakers", "04-tom-becker-plumbing.txt": "text+speakers",
        "05-priya-nair-agency.docx": "text+speakers", "06-lucas-silva-cafe.md": "text+speakers"}
    parts = {r["filename"]: r["transcript"]["participant"] for r in res}
    assert parts["03-aisha-bello-accountant.txt"] == "Aisha Bello"
    assert parts["05-priya-nair-agency.docx"] == "Priya Nair"

    transcripts = {t["title"]: t for t in client.get(f"/api/v1/projects/{pid}/transcripts").json()}
    priya = client.get(f"/api/v1/projects/{pid}/transcripts/{transcripts['05-priya-nair-agency']['id']}").json()
    assert priya["body"].startswith("Priya Nair - agency operations")  # the title line is kept
    assert priya["segments"][-1]["start_ms"] == 72_000

    rep = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv",
                      files={"file": ("dovetail-highlights.csv", (SAMPLE / "dovetail-highlights.csv").read_bytes())}).json()
    assert rep["rows"] == 15 and rep["created"] == 14
    assert rep["linked_to_transcript"] == 13 and rep["unlinked"] == 1
    assert rep["errors"] == [{"row": 15, "message": "empty 'Highlight' cell; row skipped"}]
    assert set(rep["tags_created"]) == {"Onboarding", "Bank sync", "Reminders", "Mobile", "Pricing", "Export",
                                        "Accountants", "Payments"}
    assert rep["unmapped_headers"] == []

    highlights = client.get(f"/api/v1/projects/{pid}/highlights").json()
    for h in highlights:
        if h["transcript_id"]:
            t = client.get(f"/api/v1/projects/{pid}/transcripts/{h['transcript_id']}").json()
            assert t["body"][h["start_offset"]:h["end_offset"]] == h["text"]
    assert sum(1 for h in highlights if h["start_ms"] is not None) >= 10

    # A researcher adds a highlight by hand and tags it with a new workspace tag.
    tom = client.get(f"/api/v1/projects/{pid}/transcripts/{transcripts['04-tom-becker-plumbing']['id']}").json()
    phrase = "It takes her two full days a week."
    s = tom["body"].index(phrase)
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "Manual data entry", "color": "#cc5500"}).json()
    h = client.post(f"/api/v1/projects/{pid}/highlights", json={
        "transcript_id": tom["id"], "start_offset": s, "end_offset": s + len(phrase), "tag_ids": [tag["id"]]}).json()
    assert h["start_ms"] == 15_000

    counts = {t["name"]: t["highlight_count"] for t in client.get(f"/api/v1/workspaces/{wid}/tags").json()}
    assert counts["Pricing"] == 2 and counts["Mobile"] == 4 and counts["Accountants"] == 3 and counts["Manual data entry"] == 1

    # Search finds the pricing theme across interviews, and the tag filter narrows it to highlights.
    hits = client.get(f"/api/v1/workspaces/{wid}/search", params={"q": "per seat pricing"}).json()
    titles = {x["title"] for x in hits if x["kind"] == "transcript"}
    assert {"02-marco-rossi-designer", "03-aisha-bello-accountant", "05-priya-nair-agency"} <= titles
    pricing = next(t for t in client.get(f"/api/v1/workspaces/{wid}/tags").json() if t["name"] == "Pricing")
    only = client.get(f"/api/v1/projects/{pid}/search", params={"q": "seat", "tag_id": pricing["id"]}).json()
    assert len(only) == 2 and {x["kind"] for x in only} == {"highlight"}
    phrase_hits = client.get(f"/api/v1/projects/{pid}/search", params={"q": '"bank sync" -accountant'}).json()
    assert phrase_hits and all("aisha" not in x["title"] for x in phrase_hits)

    # The web pages render the whole set.
    assert client.get(f"/p/{pid}").status_code == 200
    page = client.get(f"/p/{pid}/t/{tom['id']}").text
    assert 'data-ts="0:15"' in page and "Manual data entry" in page
    assert "Payments" in client.get(f"/p/{pid}/highlights").text

    # Importing the same CSV again changes nothing.
    again = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv",
                        files={"file": ("dovetail-highlights.csv", (SAMPLE / "dovetail-highlights.csv").read_bytes())}).json()
    assert again["created"] == 0 and again["skipped_duplicates"] == 14

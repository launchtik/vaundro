"""Research reports (app/reports.py, app/reports_web.py) and their PDF (app/report_pdf.py)."""
import re
import shutil
import subprocess
import uuid

import pytest
from sqlalchemy import select

from app import report_pdf, reports
from app.db import SessionLocal
from app.models import Highlight, Project, Report, ReportQuote
from tests.helpers import make_project
from tests.test_auth import add_member

MINA = "Setup took three weeks because nobody owned the import. Pricing was fine for us."
BEN = "We set it up in an afternoon. The import just worked for our team."
ANON = "Honestly the import scared our finance team."


def _hl(client, pid, tid, body, phrase):
    s = body.index(phrase)
    r = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": tid, "start_offset": s, "end_offset": s + len(phrase)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def study(client):
    ws, proj = make_project(client, "Report study")
    pid = proj["id"]

    def interview(title, participant, body):
        return client.post(f"/api/v1/projects/{pid}/transcripts",
                           json={"title": title, "participant": participant, "body": body,
                                 "allow_duplicate": True}).json()["id"]

    m1 = interview("Mina, first call", "Mina Park", MINA)
    m2 = interview("Mina, follow-up", "mina park", MINA)
    ben = interview("Ben", "Ben Ito", BEN)
    anon = interview("Call 4", None, ANON)
    h = {
        "slow": _hl(client, pid, m1, MINA, "Setup took three weeks"),
        "owner": _hl(client, pid, m2, MINA, "nobody owned the import"),
        "fast": _hl(client, pid, ben, BEN, "We set it up in an afternoon"),
        "scared": _hl(client, pid, anon, ANON, "the import scared our finance team"),
        "price": _hl(client, pid, m1, MINA, "Pricing was fine for us"),
    }
    _, other = make_project(client, "Someone else's study")
    oid = client.post(f"/api/v1/projects/{other['id']}/transcripts",
                      json={"title": "Elsewhere", "body": BEN}).json()["id"]
    foreign = _hl(client, other["id"], oid, BEN, "The import just worked")
    return {"ws": ws, "pid": pid, "h": h, "foreign": foreign, "tids": {"m1": m1, "ben": ben}}


def _make(client, pid, title="Onboarding readout"):
    r = client.post(f"/p/{pid}/reports", data={"title": title}, follow_redirects=False)
    assert r.status_code == 303, r.text
    m = re.search(r"/r/([0-9a-f-]{36})", r.headers["location"])
    return m.group(1)


def _finding(client, pid, rid, title, body=""):
    r = client.post(f"/p/{pid}/r/{rid}/findings", data={"title": title, "body": body}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"].split("#f-")[1]


def _add(client, pid, rid, ids, to="report", stance="supports"):
    return client.post(f"/p/{pid}/r/{rid}/quotes", data={"h": ids, "to": to, "stance": stance},
                       follow_redirects=True)


@pytest.fixture(scope="module")
def built(client, study):
    pid, h = study["pid"], study["h"]
    rid = _make(client, pid)
    client.post(f"/p/{pid}/r/{rid}/edit", data={
        "title": "Onboarding readout", "summary": "Import is where new teams stall.",
        "objectives": "Learn why setup takes so long.", "limitations": "Four interviews, one market.",
        "recommendations": "Give every import an owner."})
    f1 = _finding(client, pid, rid, "Imports stall without an owner", "Teams wait on someone to own it.")
    f2 = _finding(client, pid, rid, "Pricing is not the blocker")
    _add(client, pid, rid, [h["slow"], h["owner"], h["scared"]], to=f1)
    _add(client, pid, rid, [h["fast"]], to=f1, stance="contradicts")
    _add(client, pid, rid, [h["price"]], to=f2)
    return {"rid": rid, "f1": f1, "f2": f2}


# --- building a report ------------------------------------------------------------------------------

def test_reports_list_and_page_show_the_report(client, study, built):
    pid, rid = study["pid"], built["rid"]
    listing = client.get(f"/p/{pid}/reports").text
    assert "Onboarding readout" in listing
    page = client.get(f"/p/{pid}/r/{rid}").text
    for text in ("Import is where new teams stall.", "Imports stall without an owner", "Give every import an owner.",
                 "Setup took three weeks", "We set it up in an afternoon"):
        assert text in page
    assert f'href="/p/{pid}/reports"' in client.get(f"/p/{pid}").text


def test_a_finding_counts_people_not_quotes(client, study, built):
    # three quotes for the finding: two from Mina (two interviews) and one unnamed call
    page = client.get(f"/p/{study['pid']}/r/{built['rid']}").text
    assert "3 highlights · 3 interviews · 2 participants" in page
    assert "1 highlight · 1 interview · 1 participant" in page  # the evidence against


def test_each_quote_links_to_its_place_in_the_interview(client, study, built):
    page = client.get(f"/p/{study['pid']}/r/{built['rid']}").text
    assert re.search(rf'href="/p/{study["pid"]}/t/{study["tids"]["m1"]}\?at=\d+-\d+#found"', page)


def test_sources_are_numbered_once_per_interview(client, study, built):
    with SessionLocal() as db:
        p = db.get(Project, uuid.UUID(study["pid"]))
        rv = reports.view(db, p, db.get(Report, uuid.UUID(built["rid"])))
    assert [s.label for s in rv.sources] == ["S1", "S2", "S3", "S4"]
    assert len({s.transcript_id for s in rv.sources}) == 4
    assert [p.name for p in rv.participants][:1] == ["Mina Park"]
    assert rv.total.label == "5 highlights · 4 interviews · 3 participants"


def test_the_same_highlight_is_not_added_twice_to_one_place(client, study, built):
    page = _add(client, study["pid"], built["rid"], [study["h"]["slow"]], to=built["f1"]).text
    assert "Nothing new to add. 1 was already there." in page


def test_highlights_from_another_project_are_ignored(client, study, built):
    page = _add(client, study["pid"], built["rid"], [study["foreign"]]).text
    assert "Nothing new to add." in page
    assert "The import just worked" not in client.get(f"/p/{study['pid']}/r/{built['rid']}").text


def test_adding_nothing_goes_back_to_the_picker(client, study, built):
    r = client.post(f"/p/{study['pid']}/r/{built['rid']}/quotes", data={"to": "report"}, follow_redirects=False)
    assert r.status_code == 303 and "/add" in r.headers["location"]


def test_the_picker_finds_highlights_by_words(client, study, built):
    page = client.get(f"/p/{study['pid']}/r/{built['rid']}/add", params={"q": "afternoon"}).text
    assert "We set it up in an afternoon" in page
    assert "Setup took three weeks" not in page
    assert client.get(f"/p/{study['pid']}/r/{built['rid']}/add", params={"q": "100%_"}).status_code == 200


def test_findings_move_and_quotes_change_sides(client, study):
    pid, h = study["pid"], study["h"]
    rid = _make(client, pid, "Order test")
    a = _finding(client, pid, rid, "First")
    b = _finding(client, pid, rid, "Second")
    client.post(f"/p/{pid}/r/{rid}/findings/{b}/up")
    page = client.get(f"/p/{pid}/r/{rid}").text
    assert page.index("Second") < page.index("First")
    _add(client, pid, rid, [h["fast"]], to=a)
    with SessionLocal() as db:
        qid = db.scalar(select(ReportQuote.id).where(ReportQuote.report_id == uuid.UUID(rid)))
    client.post(f"/p/{pid}/r/{rid}/quotes/{qid}/contradicts", data={"back": f"f-{a}"})
    with SessionLocal() as db:
        rv = reports.view(db, db.get(Project, uuid.UUID(pid)), db.get(Report, uuid.UUID(rid)))
        fv = next(f for f in rv.findings if str(f.f.id) == a)
        assert (len(fv.supports), len(fv.contradicts)) == (0, 1)
    client.post(f"/p/{pid}/r/{rid}/findings/{a}/delete")
    with SessionLocal() as db:
        rv = reports.view(db, db.get(Project, uuid.UUID(pid)), db.get(Report, uuid.UUID(rid)))
        assert [f.f.title for f in rv.findings] == ["Second"]
        assert rv.empty or not rv.quotes


def test_a_deleted_highlight_keeps_its_words_in_the_report(client, study):
    pid = study["pid"]
    tid = client.post(f"/api/v1/projects/{pid}/transcripts",
                      json={"title": "Short call", "participant": "Ana", "body": "The trial ended too soon."}).json()["id"]
    hid = _hl(client, pid, tid, "The trial ended too soon.", "The trial ended too soon")
    rid = _make(client, pid, "Snapshot test")
    _add(client, pid, rid, [hid])
    assert client.delete(f"/api/v1/projects/{pid}/highlights/{hid}").status_code in (200, 204)
    with SessionLocal() as db:
        assert db.get(Highlight, uuid.UUID(hid)) is None
        rv = reports.view(db, db.get(Project, uuid.UUID(pid)), db.get(Report, uuid.UUID(rid)))
    assert [q.text for q in rv.quotes] == ["The trial ended too soon"]
    assert rv.quotes[0].removed and rv.removed == 1
    assert "The trial ended too soon" in client.get(f"/p/{pid}/r/{rid}").text


def test_titles_are_required_and_trimmed(client, study):
    r = client.post(f"/p/{study['pid']}/reports", data={"title": "   "}, follow_redirects=True)
    assert "title" in r.text.lower()
    with SessionLocal() as db:
        assert db.query(Report).filter(Report.title == "").count() == 0


# --- PDF ---------------------------------------------------------------------------------------------

def test_pdf_downloads_with_a_safe_filename(client, study, built):
    r = client.get(f"/p/{study['pid']}/r/{built['rid']}/pdf")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")
    assert 'filename="onboarding-readout.pdf"' in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"


def test_pdf_with_one_participant_in_many_interviews(client, study, built):
    import dataclasses
    with SessionLocal() as db:
        p = db.get(Project, uuid.UUID(study["pid"]))
        rv = reports.view(db, p, db.get(Report, uuid.UUID(built["rid"])))
        many = [f"Interview number {i} with a longish title" for i in range(400)]
        rv.participants[0] = dataclasses.replace(rv.participants[0], interviews=many)
        assert report_pdf.render(rv, p.name, "https://app.example.com/").startswith(b"%PDF")  # was a 500
    assert report_pdf._some(many).endswith("; and 386 more")


def test_pdf_holds_the_report_text_and_links_to_sources(client, study, built):
    with SessionLocal() as db:
        p = db.get(Project, uuid.UUID(study["pid"]))
        rv = reports.view(db, p, db.get(Report, uuid.UUID(built["rid"])))
        data = report_pdf.render(rv, p.name, "https://app.example.com/")
    # links are plain annotation objects, readable without a PDF library
    assert f"(https://app.example.com/p/{study['pid']}/t/".encode() in data
    assert data.count(b"/Subtype /Link") >= 5
    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext not installed; text check skipped")
    out = subprocess.run(["pdftotext", "-enc", "UTF-8", "-", "-"], input=data, capture_output=True, check=True)
    text = " ".join(out.stdout.decode().split())
    for words in ("Onboarding readout", "Imports stall without an owner", "Setup took three weeks",
                  "Give every import an owner", "3 highlights · 3 interviews · 2 participants"):
        assert words in text, words
    assert "against" in text.lower()


def test_pdf_survives_text_the_fonts_lack():
    assert report_pdf.missing_characters("plain words, café, Привет") == set()
    assert report_pdf.missing_characters("면접 🙂") >= {"면"} or report_pdf.fallback_font() is not None


# --- who can do what ----------------------------------------------------------------------------------

def test_viewers_read_and_download_but_cannot_change(client, new_client, study, built):
    pid, rid = study["pid"], built["rid"]
    viewer, outsider = new_client(), new_client()
    add_member(client, study["ws"], viewer.email, "viewer")
    assert viewer.get(f"/p/{pid}/r/{rid}").status_code == 200
    assert viewer.get(f"/p/{pid}/r/{rid}/pdf").content.startswith(b"%PDF")
    page = viewer.get(f"/p/{pid}/r/{rid}").text
    assert f'action="/p/{pid}/r/{rid}/edit"' not in page
    assert viewer.post(f"/p/{pid}/reports", data={"title": "Mine"}).status_code == 403
    assert viewer.post(f"/p/{pid}/r/{rid}/delete").status_code == 403
    assert viewer.get(f"/p/{pid}/r/{rid}/add").status_code == 403
    for path in (f"/p/{pid}/reports", f"/p/{pid}/r/{rid}", f"/p/{pid}/r/{rid}/pdf"):
        assert outsider.get(path).status_code == 404, path


def test_a_report_from_another_project_is_not_found(client, study, built):
    _, other = make_project(client, "Unrelated")
    assert client.get(f"/p/{other['id']}/r/{built['rid']}").status_code == 404
    assert client.get(f"/p/{study['pid']}/r/{uuid.uuid4()}").status_code == 404


def test_deleting_a_report_keeps_the_highlights_and_is_logged(client, study):
    pid = study["pid"]
    rid = _make(client, pid, "Throwaway")
    _add(client, pid, rid, [study["h"]["price"]])
    r = client.post(f"/p/{pid}/r/{rid}/delete", follow_redirects=True)
    assert "Report deleted" in r.text
    with SessionLocal() as db:
        assert db.get(Report, uuid.UUID(rid)) is None
        assert db.get(Highlight, uuid.UUID(study["h"]["price"])) is not None
    assert "Report deleted" in client.get(f"/w/{study['ws']['slug']}/audit").text


def test_reports_are_in_the_workspace_export(client, study, built):
    import io
    import json
    import zipfile

    r = client.get(f"/w/{study['ws']['slug']}/export")
    assert r.status_code == 200, r.text[:200]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    pj = next(n for n in z.namelist() if n.endswith("project.json") and "Report-study" in n.replace(" ", "-"))
    rep = next(x for x in json.loads(z.read(pj))["reports"] if x["id"] == built["rid"])
    assert rep["summary"] == "Import is where new teams stall."
    assert [f["title"] for f in rep["findings"]] == ["Imports stall without an owner", "Pricing is not the blocker"]
    assert {q["stance"] for q in rep["quotes"]} == {"supports", "contradicts"}


# --- Markdown and "Copy with source" ------------------------------------------------------------------

def test_markdown_download_holds_the_report(client, study, built):
    r = client.get(f"/p/{study['pid']}/r/{built['rid']}/md")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert 'filename="onboarding-readout.md"' in r.headers["content-disposition"]
    md = r.text
    assert md.startswith("# Onboarding readout\n")
    for text in ("## Summary", "Import is where new teams stall.", "### 1. Imports stall without an owner",
                 "*Evidence: 3 highlights · 3 interviews · 2 participants*",
                 "*Against this finding: 1 highlight · 1 interview · 1 participant*",
                 "> “We set it up in an afternoon”", "## Sources", "| Mina Park |"):
        assert text in md, text
    assert md.index("## Findings") < md.index("## Limitations") < md.index("## Sources")
    assert re.search(rf"\[S\d\]\(http://testserver/p/{study['pid']}/t/[0-9a-f-]+\?at=\d+-\d+#found\)", md)


def test_markdown_keeps_table_cells_and_quote_lines_intact():
    from types import SimpleNamespace as N

    from app import report_md
    from app.spread import Spread

    src = reports.Source(n=1, title="A | B", participant="Mina", interview_date=None, transcript_id=None)
    q = reports.QuoteView(q=N(stance="supports"), text="line one\n\nline two", removed=True, source=src)
    rv = reports.ReportView(report=N(title="T", project_id=uuid.uuid4(), summary="", objectives="", limitations="",
                                     recommendations=""),
                            findings=[], quotes=[q], sources=[src],
                            participants=[reports.Participant("Mina", ["A | B"], 1)], total=Spread(), removed=1)
    md = report_md.render(rv, "P", "https://x.example")
    assert "| Mina | A \\| B | 1 |" in md
    assert "> “line one\n>\n> line two”\n>\n> — Mina, A | B (since removed from the project) [S1]" in md


def test_viewers_can_download_markdown(client, new_client, study, built):
    viewer = new_client()
    add_member(client, study["ws"], viewer.email, "viewer")
    assert viewer.get(f"/p/{study['pid']}/r/{built['rid']}/md").text.startswith("# Onboarding readout")
    assert new_client().get(f"/p/{study['pid']}/r/{built['rid']}/md").status_code == 404


def _copy_buttons(html):
    import html as h
    return [(h.unescape(t), link) for t, link in
            re.findall(r'data-copy="([^"]*)" data-link="([^"]*)">Copy with source', html)]


def test_highlight_cards_copy_the_quote_with_its_source(client, study):
    buttons = _copy_buttons(client.get(f"/p/{study['pid']}/highlights").text)
    slow = next(b for b in buttons if "Setup took three weeks" in b[0])
    assert slow[0] == "“Setup took three weeks”\n— Mina Park, Mina, first call"
    assert re.fullmatch(rf"/p/{study['pid']}/t/[0-9a-f-]+\?at=\d+-\d+#found", slow[1])
    anon = next(b for b in buttons if "finance team" in b[0])
    assert anon[0].endswith("\n— Call 4")
    ws_buttons = _copy_buttons(client.get(f"/w/{study['ws']['slug']}/highlights").text)
    assert any(b[0] == slow[0] for b in ws_buttons)


def test_report_quotes_copy_with_source(client, study, built):
    buttons = _copy_buttons(client.get(f"/p/{study['pid']}/r/{built['rid']}").text)
    assert ("“We set it up in an afternoon”\n— Ben Ito, Ben") in [b[0] for b in buttons]
    assert all(b[1].startswith(f"/p/{study['pid']}/t/") for b in buttons)

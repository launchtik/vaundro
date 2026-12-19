import json

import pytest

from app.importers.dovetail_csv import CsvImportError, detect_mapping, read_csv, split_tags
from tests.helpers import make_project

VTT = b"""WEBVTT

00:00:01.000 --> 00:00:05.000
<v Interviewer>How do you keep track of interviews?

00:00:06.000 --> 00:00:14.000
<v Hana Kim>Honestly it\xe2\x80\x99s a mess. We tag things in   Dovetail but nobody searches it.
"""

CSV = """Highlight,Title,Tags,Note,Created
"it's a mess. We tag things in Dovetail",Messy tagging,"Search; Tagging pain",Hana Kim interview,2026-11-03
"nobody searches it",,Search,hana kim interview.vtt,2026-11-03
"A quote from a call we never uploaded",,"Pricing",Call with Omar,2026-11-04
,,,,
"""


def _upload_vtt(client, pid, name="Hana Kim interview.vtt"):
    return client.post(f"/api/v1/projects/{pid}/transcripts/upload", files={"file": (name, VTT)}).json()


def _import(client, pid, data, **form):
    return client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv",
                       files={"file": ("highlights.csv", data)}, data=form)


def test_import_links_quotes_to_transcripts(client):
    ws, proj = make_project(client)
    pid = proj["id"]
    t = _upload_vtt(client, pid)
    r = _import(client, pid, CSV.encode())
    assert r.status_code == 200, r.text
    rep = r.json()
    assert (rep["rows"], rep["created"], rep["linked_to_transcript"], rep["unlinked"]) == (4, 3, 2, 1)
    assert rep["mapping"] == {"text": "Highlight", "title": "Title", "tags": "Tags", "transcript": "Note", "created": "Created"}
    assert sorted(rep["tags_created"]) == ["Pricing", "Search", "Tagging pain"]
    assert rep["errors"] == []  # the fully blank row is ignored silently

    hs = client.get(f"/api/v1/projects/{pid}/highlights").json()
    linked = [h for h in hs if h["transcript_id"]]
    assert {h["transcript_id"] for h in linked} == {t["id"]}
    first = next(h for h in linked if h["note"] == "Messy tagging")
    # Curly apostrophe and doubled spaces in the transcript still match; text comes from the transcript.
    assert first["text"] == "it’s a mess. We tag things in   Dovetail"
    assert t["body"][first["start_offset"]:first["end_offset"]] == first["text"]
    assert first["start_ms"] == 6000
    unlinked = next(h for h in hs if not h["transcript_id"])
    assert unlinked["note"] == "Source: Call with Omar" and unlinked["start_offset"] is None

    search_tag = next(x for x in client.get(f"/api/v1/workspaces/{ws['id']}/tags").json() if x["name"] == "Search")
    assert search_tag["project_id"] == pid and search_tag["highlight_count"] == 2


def test_reimport_is_idempotent_and_dry_run_writes_nothing(client):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload_vtt(client, pid)
    dry = _import(client, pid, CSV.encode(), dry_run="true").json()
    assert dry["dry_run"] and dry["created"] == 3
    assert client.get(f"/api/v1/projects/{pid}/highlights").json() == []
    assert _import(client, pid, CSV.encode()).json()["created"] == 3
    again = _import(client, pid, CSV.encode()).json()
    assert again["created"] == 0 and again["skipped_duplicates"] == 3 and again["tags_created"] == []


def test_explicit_mapping_and_semicolon_csv(client):
    _, proj = make_project(client)
    pid = proj["id"]
    data = "Zitat;Schlagworte;Quelle\n\"Exports are painful\";Export;Interview 1\n".encode()
    bad = _import(client, pid, data)
    assert bad.status_code == 422 and "Zitat" in bad.json()["detail"]
    ok = _import(client, pid, data, mapping=json.dumps({"text": "Zitat", "tags": "Schlagworte", "transcript": "Quelle"}))
    assert ok.status_code == 200, ok.text
    assert ok.json()["created"] == 1 and ok.json()["tags_created"] == ["Export"]
    wrong = _import(client, pid, data, mapping=json.dumps({"text": "Nope"}))
    assert wrong.status_code == 422 and "not in the file" in wrong.json()["detail"]
    assert _import(client, pid, data, mapping="{oops").status_code == 422


def test_reuses_existing_workspace_tag(client):
    ws, proj = make_project(client)
    pid = proj["id"]
    client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "search"})
    rep = _import(client, pid, b"Highlight,Tags\nfind stuff,Search\n").json()
    assert rep["tags_created"] == []
    h = client.get(f"/api/v1/projects/{pid}/highlights").json()[0]
    assert h["tags"][0]["name"] == "search" and h["tags"][0]["project_id"] is None


def test_row_errors_are_reported(client):
    _, proj = make_project(client)
    rep = _import(client, proj["id"], b"Highlight,Tags\n,Orphan tag\nreal quote,\n").json()
    assert rep["created"] == 1 and rep["errors"] == [{"row": 1, "message": "empty 'Highlight' cell; row skipped"}]


def test_quote_without_source_matches_unique_transcript(client):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload_vtt(client, pid)
    rep = _import(client, pid, b"Text\nnobody searches it\n").json()
    assert rep["linked_to_transcript"] == 1


def test_helpers():
    assert split_tags("a, b, A") == ["a", "b"]
    assert split_tags("Pricing, annual; Churn") == ["Pricing, annual", "Churn"]
    assert detect_mapping(["Highlight content", "Tag names", "Data title"]) == {
        "text": "Highlight content", "tags": "Tag names", "transcript": "Data title"}
    headers, rows = read_csv("﻿Highlight\tTags\nhi\tx\n".encode())
    assert headers == ["Highlight", "Tags"] and rows[0]["Tags"] == "x"
    with pytest.raises(CsvImportError, match="empty"):
        read_csv(b"")


def test_dovetail_link_kept_only_when_the_row_has_one(client):
    ws, proj = make_project(client)
    pid = proj["id"]
    data = ("Highlight,Title,Highlight URL\n"
            "With a link,Linked,https://dovetail.com/data/abc\n"
            "Without a link,Unlinked,\n").encode()
    r = _import(client, pid, data)
    assert r.status_code == 200, r.text
    notes = {h["text"]: h["note"] for h in client.get(f"/api/v1/projects/{pid}/highlights").json()}
    assert notes["With a link"] == "Linked\nDovetail: https://dovetail.com/data/abc"
    assert notes["Without a link"] == "Unlinked"


def test_a_time_too_large_for_a_number_is_dropped():
    from app.importers.dovetail_csv import _time
    assert _time("9" * 400) is None and _time("9" * 400 + "ms") is None  # was OverflowError: a 500
    assert (_time("62.5"), _time("1500ms"), _time("0:01:02")) == (62500, 1500, 62000)

"""Dovetail importer checked against large synthetic exports (tests/dovetail_synth.py).

These are not real Dovetail files: no real export has been available. Results and the gap that remains are in
docs/dovetail-import-validation.md.

By default the sizes are small enough for every test run. VAUNDRO_IMPORT_SCALE=large runs the sizes the
validation doc reports (100 interviews of 45 minutes, 3,000 highlights plus 300 orphans) and prints timings.
"""
import csv
import io
import os
import re
import time

import pytest

from app.importers import dovetail_csv
from app.importers.dovetail_csv import split_tags
from app.textmatch import find_span
from tests import dovetail_synth as synth
from tests.helpers import make_project

LARGE = os.environ.get("VAUNDRO_IMPORT_SCALE") == "large"
N_INTERVIEWS, MINUTES, PER, ORPHANS = (100, 45, 30, 300) if LARGE else (6, 8, 8, 5)
TIMINGS: dict[str, float] = {}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("“", '"').replace("”", '"')).strip()


@pytest.fixture(scope="module")
def export():
    ivs = synth.make_interviews(N_INTERVIEWS, MINUTES)
    rows = synth.make_highlights(ivs, PER, orphans=ORPHANS)
    return ivs, rows


def _project_with_transcripts(client, ivs, name="Dovetail validation"):
    ws, proj = make_project(client, name)
    t0 = time.perf_counter()
    for i in range(0, len(ivs), 20):
        files = [("files", (iv.name + ".vtt", iv.vtt(), "text/vtt")) for iv in ivs[i:i + 20]]
        res = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload-batch", files=files).json()
        assert all(r["ok"] for r in res), res
    TIMINGS[f"upload {len(ivs)} transcripts"] = time.perf_counter() - t0
    return ws, proj


def _import(client, pid, data, **form):
    r = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv", files={"file": ("highlights.csv", data)},
                    data=form)
    assert r.status_code == 200, r.text
    return r.json()


def _highlights(client, pid):
    return client.get(f"/api/v1/projects/{pid}/highlights").json()


def test_alignment_positions_tags_and_unicode(client, export):
    ivs, rows = export
    ws, proj = _project_with_transcripts(client, ivs)
    pid = proj["id"]
    transcripts = {t["title"]: t for t in client.get(f"/api/v1/projects/{pid}/transcripts").json()}
    assert len(transcripts) == len(ivs)

    # Transcript alignment: every cue's text sits at its segment's offset, with its time.
    for iv in ivs[:5]:
        t = client.get(f"/api/v1/projects/{pid}/transcripts/{transcripts[iv.name]['id']}").json()
        segs = t["segments"]
        assert len(segs) == len(iv.cues)
        for seg, (start, _end, who, txt) in zip(segs, iv.cues):
            assert seg["start_ms"] == start and seg["speaker"] == who
            assert t["body"][seg["offset"]:seg["offset"] + seg["length"]] == f"{who}: {txt}"

    data = synth.to_csv(rows)
    t0 = time.perf_counter()
    preview = _import(client, pid, data, dry_run="true")
    TIMINGS["preview"] = time.perf_counter() - t0
    assert _highlights(client, pid) == []                   # the preview saved nothing
    t0 = time.perf_counter()
    report = _import(client, pid, data)
    TIMINGS["import"] = time.perf_counter() - t0
    for k in ("rows", "created", "linked_to_transcript", "unlinked", "skipped_duplicates", "tags_created"):
        assert preview[k] == report[k], k                   # preview accuracy
    assert report["rows"] == len(rows) and report["created"] == len(rows)
    assert report["linked_to_transcript"] == len(rows) - ORPHANS and report["unlinked"] == ORPHANS
    assert set(report["unmapped_headers"]) == {"Sentiment", "Workspace"}
    assert report["errors"] == []

    by_ref = {}
    for h in _highlights(client, pid):
        by_ref[h["id"]] = h
    bodies = {}
    cues = {iv.name: iv for iv in ivs}
    hls = list(by_ref.values())
    by_text = {_norm(h["text"]): h for h in hls}
    checked = 0
    for row in rows:
        h = by_text.get(_norm(row["Highlight"]))
        assert h is not None, row["Highlight"]
        # Tag preservation, including non-Latin names.
        assert sorted(t["name"] for t in h["tags"]) == sorted(split_tags(row["Tags"]))
        if row["Highlight ID"].startswith("orphan"):
            assert h["transcript_id"] is None and h["start_offset"] is None
            continue
        tid = h["transcript_id"]
        iv = cues[row["Note"].removesuffix(".vtt")]
        assert tid == transcripts[iv.name]["id"]
        if tid not in bodies:
            bodies[tid] = client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()["body"]
        body = bodies[tid]
        # Highlight positioning: the stored text is exactly the transcript's text at the offsets, and it is
        # the row's quote apart from whitespace and quote marks.
        assert body[h["start_offset"]:h["end_offset"]] == h["text"]
        assert _norm(h["text"]) == _norm(row["Highlight"])
        # The time is the start of the cue the quote came from.
        cue = next(c for c in iv.cues if _norm(row["Highlight"]).split(". ")[0] in _norm(c[3]))
        assert h["start_ms"] == cue[0]
        checked += 1
    assert checked == len(rows) - ORPHANS

    # The same export without a source column: every quote is looked for in every transcript.
    cols = [h for h in synth.HEADERS if h not in ("Note", "Highlight ID")]
    t0 = time.perf_counter()
    blind = _import(client, pid, synth.to_csv(rows, cols), dry_run="true")
    TIMINGS["preview, no source column"] = time.perf_counter() - t0
    assert blind["linked_to_transcript"] == len(rows) - ORPHANS and blind["unlinked"] == ORPHANS


def test_duplicates_and_repeated_imports(client, export):
    ivs, rows = export
    ws, proj = _project_with_transcripts(client, ivs[:3], "Dovetail repeats")
    pid = proj["id"]
    mine = [r for r in rows if r["Note"].removesuffix(".vtt") in {iv.name for iv in ivs[:3]}]
    doubled = synth.to_csv(mine + mine[:4])                  # the same rows twice in one file
    first = _import(client, pid, doubled)
    assert first["created"] == len(mine) and first["skipped_duplicates"] == 4
    again = _import(client, pid, doubled)                    # the same file again
    assert again["created"] == 0 and again["skipped_duplicates"] == len(mine) + 4
    extra = dict(mine[0], **{"Highlight ID": "hl_new", "Highlight": mine[1]["Highlight"]})
    grown = _import(client, pid, synth.to_csv(mine + [extra]))   # a later export with one new row
    assert grown["created"] == 1 and grown["skipped_duplicates"] == len(mine)
    assert len(_highlights(client, pid)) == len(mine) + 1
    # Without an id column, a re-import still skips rows it has seen (by source + quote).
    no_id = [h for h in synth.HEADERS if h != "Highlight ID"]
    ws2, proj2 = _project_with_transcripts(client, ivs[:1], "Dovetail repeats, no ids")
    part = [r for r in mine if r["Note"].removesuffix(".vtt") == ivs[0].name]
    assert _import(client, proj2["id"], synth.to_csv(part, no_id))["created"] == len(part)
    assert _import(client, proj2["id"], synth.to_csv(part, no_id))["skipped_duplicates"] == len(part)


def test_missing_and_extra_columns(client, export):
    ivs, rows = export
    ws, proj = _project_with_transcripts(client, ivs[:2], "Dovetail columns")
    pid = proj["id"]
    mine = [r for r in rows if r["Note"].removesuffix(".vtt") in {ivs[0].name, ivs[1].name}]
    # No source column: each quote is unique, so it is still placed in its transcript.
    only_text = _import(client, pid, synth.to_csv(mine, ["Highlight", "Highlight ID"]), dry_run="true")
    assert only_text["linked_to_transcript"] == len(mine) and only_text["tags_created"] == []
    # Extra columns are listed as ignored, not an error.
    wide = [dict(r, **{"Cluster": "x", "Votes": "3"}) for r in mine]
    rep = _import(client, pid, synth.to_csv(wide, synth.HEADERS + ["Cluster", "Votes"]), dry_run="true")
    assert {"Cluster", "Votes", "Sentiment", "Workspace"} <= set(rep["unmapped_headers"])
    # Unknown column names: a clear error that lists what was found, then a mapping fixes it.
    renamed = [{"Snippet": r["Highlight"], "Labels X": r["Tags"]} for r in mine]
    r = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv",
                    files={"file": ("h.csv", synth.to_csv(renamed, ["Snippet", "Labels X"]))})
    assert r.status_code == 422 and "Snippet" in r.text and "Accepted names" in r.text
    mapped = _import(client, pid, synth.to_csv(renamed, ["Snippet", "Labels X"]),
                     mapping='{"text": "Snippet", "tags": "Labels X"}', dry_run="true")
    assert mapped["created"] == len(mine) and mapped["linked_to_transcript"] == len(mine)


def test_malformed_and_unusual_files(client, export):
    ivs, rows = export
    ws, proj = _project_with_transcripts(client, ivs[:1], "Dovetail malformed")
    pid = proj["id"]
    mine = [r for r in rows if r["Note"].removesuffix(".vtt") == ivs[0].name][:6]
    good = synth.to_csv(mine).decode()
    lines = good.split("\r\n")
    # Ragged rows (too few and too many cells), blank rows, a row with an empty quote, an unclosed quote at the end.
    bad = "\r\n".join(lines[:3] + ["only one cell", "", ",,,,,,,,,,", lines[3] + ",surplus,cells"] + lines[4:-1]
                      + ['"an unclosed quote, then the file ends'])
    rep = _import(client, pid, bad.encode(), dry_run="true")
    # Rows: 1-2 good, 3 one cell, (blank line not counted), 4 empty cells, 5 surplus cells, 6-8 good, 9 unclosed.
    assert rep["rows"] == 9
    assert [e["row"] for e in rep["errors"]] == [3, 5, 9], rep["errors"]
    assert all("out of place" in e["message"] for e in rep["errors"])
    assert rep["created"] == len(mine) - 1                    # every intact row still comes through
    assert rep["linked_to_transcript"] == len(mine) - 1
    # Semicolons, a UTF-8 BOM, UTF-16 and Windows line endings all read the same rows.
    for data in (synth.to_csv(mine, delimiter=";"), b"\xef\xbb\xbf" + synth.to_csv(mine),
                 synth.to_csv(mine).decode().encode("utf-16")):
        r = _import(client, pid, data, dry_run="true")
        assert r["created"] == len(mine) and r["linked_to_transcript"] == len(mine), r
    # Not UTF-8 at all, empty, header only: clear errors, nothing saved.
    for data, words in ((good.encode("cp1252", "replace").replace(b"'", b"\x92"), "UTF-8"), (b"", "empty"),
                        (b"\r\n\r\n", "empty")):
        r = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv", files={"file": ("h.csv", data)})
        assert r.status_code == 422 and words in r.text, r.text
    header_only = _import(client, pid, synth.to_csv([]), dry_run="true")
    assert header_only["rows"] == 0 and header_only["created"] == 0
    assert _highlights(client, pid) == []


def test_interrupted_import_saves_nothing_and_can_be_rerun(client, export, monkeypatch):
    ivs, rows = export
    ws, proj = _project_with_transcripts(client, ivs[:2], "Dovetail interrupted")
    pid, wid = proj["id"], ws["id"]
    mine = [r for r in rows if r["Note"].removesuffix(".vtt") in {ivs[0].name, ivs[1].name}]
    data = synth.to_csv(mine)
    calls = {"n": 0}

    def failing(body, quote, *cache):
        calls["n"] += 1
        if calls["n"] == len(mine) // 2:
            raise ConnectionError("database connection lost")   # stands in for a crash halfway through
        return find_span(body, quote, *cache)

    monkeypatch.setattr(dovetail_csv, "find_span", failing)
    with pytest.raises(ConnectionError):
        client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv", files={"file": ("h.csv", data)})
    monkeypatch.setattr(dovetail_csv, "find_span", find_span)
    assert _highlights(client, pid) == []                     # one transaction: nothing half-imported
    assert client.get(f"/api/v1/workspaces/{wid}/tags").json() == []
    rep = _import(client, pid, data)
    assert rep["created"] == len(mine) and rep["skipped_duplicates"] == 0


def test_web_preview_matches_the_import(client, export):
    ivs, rows = export
    ws, proj = _project_with_transcripts(client, ivs[:1], "Dovetail web preview")
    pid = proj["id"]
    mine = [r for r in rows if r["Note"].removesuffix(".vtt") == ivs[0].name]
    html = client.post(f"/p/{pid}/import", files={"file": ("h.csv", synth.to_csv(mine))}, data={"dry_run": "1"}).text
    assert f"<strong>{len(mine)}</strong> highlights would be added" in html
    assert f"<strong>{len(mine)}</strong> placed in a transcript" in html
    carried = re.search(r'name="carried" value="([^"]+)"', html)[1]
    done = client.post(f"/p/{pid}/import", data={"carried": carried, "filename": "h.csv"}).text
    assert f"<strong>{len(mine)}</strong> highlights added" in done
    assert len(_highlights(client, pid)) == len(mine)


def teardown_module():
    if LARGE:
        print("\nDovetail import timings (s):", {k: round(v, 2) for k, v in TIMINGS.items()})

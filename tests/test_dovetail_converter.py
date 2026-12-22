"""The website's Dovetail export converter (site/dovetail-convert.js) writes files Vaundro's importer reads.

Runs the page's own JavaScript with Node, then reads its output with app/importers/dovetail_csv.py."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.importers import dovetail_csv

JS = Path(__file__).resolve().parent.parent / "site" / "dovetail-convert.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node isn't installed")


def _run(call: str, *args):
    script = f"const C = require({json.dumps(str(JS))}); const a = JSON.parse(process.argv[1]); " \
             f"process.stdout.write(JSON.stringify({call}));"
    out = subprocess.run(["node", "-e", script, json.dumps(list(args))], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _read(csv_text: str):
    headers, rows = dovetail_csv.read_csv(csv_text.encode())
    return dovetail_csv.detect_mapping(headers), rows


def test_alias_table_matches_the_importer():
    assert _run("C.ALIASES") == dovetail_csv.HEADER_ALIASES


def test_output_headers_map_one_to_one():
    mapping, _ = _read(_run("C.toVaundroCSV([])"))
    assert set(mapping) == set(dovetail_csv.FIELDS)


def test_csv_export_converts():
    src = ('\ufeffHighlight,Tags,Note title,Created at\r\n'
           '"She said ""too slow"", twice",Speed; Onboarding,Interview 3,2026-01-02\r\n'
           ',Empty,Interview 3,2026-01-02\r\n'
           '"Line one\nline two",Pricing,Interview 4,2026-01-03\r\n')
    res = _run("{r: C.fromCSV(a[0]), csv: C.toVaundroCSV(C.fromCSV(a[0]).highlights)}", src)
    assert res["r"]["skipped"] == 1
    mapping, rows = _read(res["csv"])
    assert [r[mapping["text"]] for r in rows] == ['She said "too slow", twice', "Line one\nline two"]
    assert dovetail_csv.split_tags(rows[0][mapping["tags"]]) == ["Speed", "Onboarding"]
    assert rows[1][mapping["transcript"]] == "Interview 4"


def test_csv_with_a_picked_column():
    src = "Quote text here,Whatever\nhello,x\n"
    assert _run("C.fromCSV(a[0]).mapping", src) == {}
    res = _run("C.fromCSV(a[0], {text: 0}).highlights", src)
    assert res[0]["text"] == "hello"


def test_api_json_converts_with_note_titles():
    pages = [{"data": [{"id": "h1", "type": "highlight", "text": "Too expensive", "note_id": "n1",
                        "tags": [{"id": "t", "title": "Price; cost"}, {"id": "u", "title": "Churn"}],
                        "start_time": 62.5, "end_time": 70, "created_at": "2026-01-02T00:00:00Z",
                        "url": "https://dovetail.com/x", "updated_at": "2026-01-02T00:00:00Z"}],
              "page": {"has_more": True}},
             {"data": [{"id": "h2", "type": "highlight", "text": "", "note_id": None, "tags": [],
                        "start_time": None, "end_time": None}]}]
    notes = {"data": [{"id": "n1", "title": "Call with Ana", "type": "note"}]}
    res = _run("{r: C.fromAPI(a[0], a[1]), csv: C.toVaundroCSV(C.fromAPI(a[0], a[1]).highlights)}", pages, notes)
    assert res["r"]["skipped"] == 1
    mapping, rows = _read(res["csv"])
    row = rows[0]
    assert row[mapping["transcript"]] == "Call with Ana"
    assert dovetail_csv.split_tags(row[mapping["tags"]]) == ["Price, cost", "Churn"]
    assert dovetail_csv._time(row[mapping["start"]]) == 62500
    assert row[mapping["id"]] == "h1"


def test_api_times_in_milliseconds_are_read_as_such():
    data = {"data": [{"text": "x", "start_time": 3_600_000, "end_time": 3_605_000, "tags": []}]}
    assert _run("C.fromAPI(a[0]).highlights[0].start", data) == "3600"

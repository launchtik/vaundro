"""QC regressions: API validation of names, titles and odd input (null, blanks, NUL, huge numbers)."""
from tests.helpers import make_project


def test_null_name_or_title_is_refused_with_422(client):
    ws, proj = make_project(client)
    pid = proj["id"]
    r = client.patch(f"/api/v1/projects/{pid}", json={"name": None})
    assert r.status_code == 422 and "name can't be empty" in r.text
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "T", "body": "hello"}).json()
    r = client.patch(f"/api/v1/projects/{pid}/transcripts/{t['id']}", json={"title": None})
    assert r.status_code == 422 and "title can't be empty" in r.text
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Pricing"}).json()
    r = client.patch(f"/api/v1/workspaces/{ws['id']}/tags/{tag['id']}", json={"name": None})
    assert r.status_code == 422 and "name can't be empty" in r.text
    # Leaving the field out still leaves it as it is.
    assert client.patch(f"/api/v1/projects/{pid}", json={"description": "d"}).json()["name"] == "Study"


def test_blank_names_are_refused_and_spaces_trimmed(client):
    r = client.post("/api/v1/workspaces", json={"name": "   ", "slug": "blank-name"})
    assert r.status_code == 422 and "name can't be blank" in r.text
    ws = client.post("/api/v1/workspaces", json={"name": "  Spaced ws ", "slug": "spaced-ws"}).json()
    assert ws["name"] == "Spaced ws"
    wid = ws["id"]
    assert client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": "  "}).status_code == 422
    proj = client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": "  Spaced  name  "}).json()
    assert proj["name"] == "Spaced  name"
    pid = proj["id"]
    assert client.patch(f"/api/v1/projects/{pid}", json={"name": " \t "}).status_code == 422
    assert client.patch(f"/api/v1/projects/{pid}", json={"name": " New "}).json()["name"] == "New"
    assert client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": "   "}).status_code == 422
    tag = client.post(f"/api/v1/workspaces/{wid}/tags", json={"name": " Mobile "}).json()
    assert tag["name"] == "Mobile"
    assert client.patch(f"/api/v1/workspaces/{wid}/tags/{tag['id']}", json={"name": "  "}).status_code == 422
    assert client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "   ", "body": "x"}).status_code == 422
    t = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": " Call ", "body": "hello", "participant": "  "}).json()
    assert t["title"] == "Call" and t["participant"] is None
    assert client.patch(f"/api/v1/projects/{pid}/transcripts/{t['id']}", json={"title": "  "}).status_code == 422
    up = client.post(f"/api/v1/projects/{pid}/transcripts/upload", data={"title": "   "},
                     files={"file": ("call-notes.txt", b"Ana: hi\nBo: hello")})
    assert up.status_code == 201 and up.json()["title"] == "Call Notes"


def test_huge_before_is_refused(client):
    ws, _ = make_project(client)
    for path in ("access-log", "audit"):
        r = client.get(f"/api/v1/workspaces/{ws['id']}/{path}", params={"before": "99999999999999999999"})
        assert r.status_code == 422, (path, r.text)
        assert client.get(f"/api/v1/workspaces/{ws['id']}/{path}", params={"before": -5}).json() == []


# --- odd files and text -------------------------------------------------------------------------------------------

def _upload(client, pid, name, data, **form):
    form.setdefault("allow_duplicate", "true")  # several tests send the same text in different encodings
    return client.post(f"/api/v1/projects/{pid}/transcripts/upload", files={"file": (name, data)}, data=form)


def test_nul_characters_are_dropped(client):
    _, proj = make_project(client)
    pid = proj["id"]
    r = _upload(client, pid, "nul.txt", b"Ana: hel\x00lo\nBo: hi\x00 there")
    assert r.status_code == 201, r.text
    assert "\x00" not in r.json()["body"] and "hello" in r.json()["body"]
    r = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Ti\x00tle", "body": "a\x00b"})
    assert r.status_code == 201 and r.json()["title"] == "Title" and r.json()["body"] == "ab"
    r = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": "raw", "body": "x\x00y", "parse": False, "participant": "A\x00na"})
    assert r.json()["body"] == "xy" and r.json()["participant"] == "Ana"
    # Web paste too.
    r = client.post(f"/p/{pid}/transcripts/paste", data={"title": "W\x00eb", "body": "Ana: o\x00k\nBo: fine"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_utf16_without_bom_is_read(client):
    _, proj = make_project(client)
    text = "Ana: Café prices went up.\nBo: Since when?\n"
    for enc in ("utf-16-le", "utf-16-be"):
        r = _upload(client, proj["id"], f"call-{enc}.txt", text.encode(enc))
        assert r.status_code == 201, r.text
        assert r.json()["body"] == "Ana: Café prices went up.\nBo: Since when?"


def test_hostile_json_is_refused_or_times_dropped(client):
    _, proj = make_project(client)
    pid = proj["id"]
    r = _upload(client, pid, "deep.json", b"[" * 100_000 + b"]" * 100_000)
    assert r.status_code == 415 and "nested too deeply" in r.json()["detail"]
    r = _upload(client, pid, "digits.json", b'{"sentences": [{"text": "hi", "start": ' + b"9" * 5000 + b"}]}")
    assert r.status_code == 415
    for start in (b'"nan"', b"NaN", b"Infinity", b"1e400", b'"1e400"', b"-5", b"1e30"):
        doc = b'{"sentences": [{"speaker": "Ana", "text": "First.", "start": ' + start + \
            b'}, {"speaker": "Bo", "text": "Second.", "start": 3}]}'
        r = _upload(client, pid, "odd.json", doc)
        assert r.status_code == 201, (start, r.text)
        t = r.json()
        assert t["segments"][0]["start_ms"] is None and t["segments"][1]["start_ms"] == 3000, start
        h = client.post(f"/api/v1/projects/{pid}/highlights",
                        json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 5})
        assert h.status_code == 201, h.text


def test_huge_vtt_hours_are_dropped(client):
    _, proj = make_project(client)
    vtt = b"WEBVTT\n\n999999:00:00.000 --> 999999:00:01.000\nAna: way out there\n"
    t = _upload(client, proj["id"], "far.vtt", vtt).json()
    assert t["segments"][0]["start_ms"] is None
    h = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 3})
    assert h.status_code == 201 and h.json()["start_ms"] is None


def test_highlight_on_a_stored_out_of_range_time_still_saves(client):
    from app.db import SessionLocal
    from app.models import Transcript
    _, proj = make_project(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "x", "body": "Ana: hello"}).json()
    with SessionLocal() as db:  # stored before the import fix
        row = db.get(Transcript, t["id"])
        row.segments = [{"start_ms": 10**30, "end_ms": None, "speaker": "Ana", "text": "hello", "offset": 0,
                         "length": 10}]
        db.commit()
    h = client.post(f"/api/v1/projects/{proj['id']}/highlights",
                    json={"transcript_id": t["id"], "start_offset": 5, "end_offset": 10})
    assert h.status_code == 201 and h.json()["start_ms"] is None


def test_big_csv_cell_is_read_without_a_dovetail_import_first(client):
    import csv
    csv.field_size_limit(131072)  # Python's default, as in a fresh process
    from importlib import reload

    from app.importers import common
    reload(common)
    _, proj = make_project(client)
    long_turn = "word " * 40_000  # 200 KB
    data = f"speaker,text\nAna,{long_turn}\nBo,short\n".encode()
    r = _upload(client, proj["id"], "long.csv", data)
    assert r.status_code == 201, r.text


def test_long_participant(client):
    _, proj = make_project(client)
    pid = proj["id"]
    r = _upload(client, pid, "a.txt", b"Ana: hi\nBo: hello", participant="p" * 300)
    assert r.status_code == 422 and "participant" in r.text
    r = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "x", "body": "y", "participant": "p" * 201})
    assert r.status_code == 422
    r = client.post(f"/p/{pid}/transcripts/paste", data={"title": "Long", "body": "Ana: hi", "participant": "p" * 500},
                    follow_redirects=False)
    assert r.status_code == 303
    t = [x for x in client.get(f"/api/v1/projects/{pid}/transcripts").json() if x["title"] == "Long"][0]
    assert t["participant"] == "p" * 200


def test_pasted_text_over_5_mb_is_refused(client):
    _, proj = make_project(client)
    r = client.post(f"/api/v1/projects/{proj['id']}/transcripts",
                    json={"title": "big", "body": "a" * (5 * 1024 * 1024 + 1)})
    assert r.status_code == 413 and "larger than 5 MB" in r.json()["detail"]


def test_one_bad_file_does_not_sink_a_batch(client, monkeypatch):
    from app.importers import transcripts
    _, proj = make_project(client)
    pid = proj["id"]
    real = transcripts.parse_file

    def flaky(name, data):
        if name == "boom.txt":
            raise RuntimeError("parser bug")
        return real(name, data)

    monkeypatch.setattr("app.services.parse_file", flaky)
    files = [("files", ("a.txt", b"Ana: hi\nBo: hello")),
             ("files", ("deep.json", b"[" * 100_000 + b"]" * 100_000)),
             ("files", ("boom.txt", b"Ana: hi")),
             ("files", ("bad.json", b"{nope")),
             ("files", ("c.txt", b"Cy: hey\nDee: yo"))]
    res = client.post(f"/api/v1/projects/{pid}/transcripts/upload-batch", files=files).json()
    assert [x["ok"] for x in res] == [True, False, False, False, True]
    assert res[2]["error"] == "this file could not be read as a transcript"
    assert res[3]["error"].startswith("this is not valid JSON")  # no repeated file name
    assert len(client.get(f"/api/v1/projects/{pid}/transcripts").json()) == 2
    # The single upload still names the file.
    r = _upload(client, pid, "bad.json", b"{nope")
    assert r.status_code == 415 and r.json()["detail"].startswith("bad.json: this is not valid JSON")


def test_quote_in_file_name_is_not_url_encoded():
    from app.services import title_from_filename
    assert title_from_filename('Interview %22Acme%22.vtt') == 'Interview "Acme"'


def test_dovetail_cell_with_nul_imports(client):
    _, proj = make_project(client)
    r = client.post(f"/api/v1/projects/{proj['id']}/imports/dovetail-csv",
                    files={"file": ("h.csv", b"Highlight,Tags\n\"a qu\x00ote\",Pri\x00cing\n")})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1 and r.json()["tags_created"] == ["Pricing"]


def test_json_escapes_for_nul_and_lone_surrogates_are_cleaned(client):
    _, proj = make_project(client)
    doc = rb'{"title": "Call\u0000 one", "sentences": [{"speaker": "A\u0000na", "text": "bad \ud800 escape"},' \
          rb' {"speaker": "Bo", "text": ["word\u0000", "list"]}]}'
    r = _upload(client, proj["id"], "esc.json", doc)
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["title"] == "Call one" and t["body"] == "Ana: bad ? escape\nBo: word list"


def test_teams_docx_arrow_layout_with_each_name_once():
    from app.importers.transcripts import parse_file
    from tests.helpers import make_docx
    data = make_docx(["0:0:0.0 --> 0:0:5.270", "Jane Doe", "Hello.", "0:0:5.270 --> 0:0:8.10", "Sam Lee", "Okay."])
    p = parse_file("teams-arrow.docx", data)
    assert p.body == "Jane Doe: Hello.\nSam Lee: Okay."
    # Two-line captions whose first line is lower-case text stay text.
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nI think that the\nsearch is slow\n\n" \
          "00:00:03.000 --> 00:00:04.000\nAnd we never\nfind anything\n"
    p = parse_file("captions.vtt", vtt.encode())
    assert p.body == "I think that the search is slow\nAnd we never find anything"


def test_single_cue_vtt_or_srt_without_header():
    from app.importers.transcripts import parse_file
    p = parse_file("one.vtt", b"00:00:01.000 --> 00:00:02.000\nAna: Just one line.\n")
    assert p.fmt == "vtt" and p.body == "Ana: Just one line." and p.segments[0]["start_ms"] == 1000
    p = parse_file("one.srt", b"1\n00:00:01,000 --> 00:00:02,000\nJust one line.\n")
    assert p.body == "Just one line." and p.segments[0]["end_ms"] == 2000


def test_dovetail_row_naming_a_shared_title_is_anchored_only_when_the_quote_decides(client):
    _, proj = make_project(client)
    pid = proj["id"]
    a = client.post(f"/api/v1/projects/{pid}/transcripts",
                    json={"title": "Call", "body": "Search is slow. Export too."}).json()
    client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Call", "body": "Search is slow. Billing is fine."})
    csv = b'Highlight,Source\n"Search is slow",Call\n"Export too",Call\n'
    r = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv", files={"file": ("h.csv", csv)}).json()
    assert r["linked_to_transcript"] == 1 and r["unlinked"] == 1
    hs = {h["text"]: h["transcript_id"] for h in client.get(f"/api/v1/projects/{pid}/highlights").json()}
    assert hs == {"Search is slow": None, "Export too": a["id"]}

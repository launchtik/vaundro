"""Duplicate-safe imports (master plan 84a, app/imports.py): duplicate warnings, the preview, undo of a whole
import, a reason for every failed file or row, help placing Dovetail highlights, and the report of each import."""
import json
import re
import uuid

from tests.helpers import make_project

VTT = b"""WEBVTT

00:00:01.000 --> 00:00:04.000
<v Interviewer>How do you send invoices today?

00:00:05.000 --> 00:00:09.500
<v Dana>By hand, every Friday, and it takes the whole afternoon.
"""
TXT = b"Interviewer: What slows you down?\nBo: Chasing late payments by email."


def _batch(client, pid, files, **data):
    return client.post(f"/api/v1/projects/{pid}/transcripts/upload-batch", files=files, data=data).json()


def _transcripts(client, pid):
    return client.get(f"/api/v1/projects/{pid}/transcripts").json()


def _project_url(client, name="Imports"):
    ws, proj = make_project(client, name)
    return proj["id"], f"/p/{proj['id']}"


# --- API ------------------------------------------------------------------------------------------------------------

def test_batch_upload_skips_duplicates_and_reports_each_file(client):
    _, proj = make_project(client)
    pid = proj["id"]
    first = _batch(client, pid, [("files", ("dana.vtt", VTT)), ("files", ("bo.txt", TXT))])
    assert [r["ok"] for r in first] == [True, True]
    assert first[0]["speakers"] == ["Interviewer", "Dana"] and first[0]["length_ms"] == 9500
    assert first[0]["batch_id"] == first[1]["batch_id"]

    # the same text again (other spacing and case), a copy within the upload, and a file that can't be read
    again = _batch(client, pid, [("files", ("dana-copy.vtt", VTT.replace(b"By hand", b"by   HAND"))),
                                 ("files", ("new.txt", b"Me: hello\nAl: fine thanks")),
                                 ("files", ("new-again.txt", b"Me: hello\nAl:   fine thanks")),
                                 ("files", ("bad.pdf", b"%PDF"))])
    dup, new, repeat, bad = again
    assert dup["ok"] is False and dup["skipped"] is True and dup["duplicate_of"] == first[0]["transcript"]["id"]
    assert "already in this project" in dup["error"]
    assert new["ok"] is True
    assert repeat["skipped"] is True and "new.txt" in repeat["error"]
    assert bad["ok"] is False and not bad["skipped"] and "not supported" in bad["error"]
    assert len(_transcripts(client, pid)) == 3

    # the batch's report says the same, with a reason for every file
    rep = client.get(f"/api/v1/projects/{pid}/imports/{again[0]['batch_id']}").json()["report"]
    assert [e["filename"] for e in rep["imported"]] == ["new.txt"]
    assert {e["filename"] for e in rep["skipped"]} == {"dana-copy.vtt", "new-again.txt"}
    assert rep["failed"][0]["filename"] == "bad.pdf" and rep["failed"][0]["reason"].endswith(".")


def test_a_duplicate_can_be_added_on_purpose(client):
    _, proj = make_project(client)
    pid = proj["id"]
    _batch(client, pid, [("files", ("dana.vtt", VTT))])
    res = _batch(client, pid, [("files", ("dana.vtt", VTT))], duplicates="allow")
    assert res[0]["ok"] is True and "Added anyway" in res[0]["note"]
    assert len(_transcripts(client, pid)) == 2


def test_dry_run_saves_nothing(client):
    _, proj = make_project(client)
    pid = proj["id"]
    _batch(client, pid, [("files", ("dana.vtt", VTT))])
    res = _batch(client, pid, [("files", ("dana.vtt", VTT)), ("files", ("bo.txt", TXT))], dry_run="true")
    assert res[0]["skipped"] is True and res[1]["ok"] is True and res[1]["batch_id"] is None
    assert len(_transcripts(client, pid)) == 1
    assert len(client.get(f"/api/v1/projects/{pid}/imports").json()) == 1


def test_single_upload_and_paste_warn_about_duplicates(client):
    _, proj = make_project(client)
    pid = proj["id"]
    up = f"/api/v1/projects/{pid}/transcripts/upload"
    assert client.post(up, files={"file": ("dana.vtt", VTT)}).status_code == 201
    r = client.post(up, files={"file": ("dana2.vtt", VTT)})
    assert r.status_code == 409 and "allow_duplicate" in r.json()["detail"] and "Dana" in r.json()["detail"]
    assert client.post(up, files={"file": ("dana2.vtt", VTT)}, data={"allow_duplicate": "true"}).status_code == 201

    paste = f"/api/v1/projects/{pid}/transcripts"
    assert client.post(paste, json={"title": "Bo", "body": TXT.decode()}).status_code == 201
    r = client.post(paste, json={"title": "Bo again", "body": TXT.decode().upper()})
    assert r.status_code == 409
    assert client.post(paste, json={"title": "Bo again", "body": TXT.decode(), "allow_duplicate": True}).status_code == 201


def test_undo_moves_the_whole_import_to_the_bin(client):
    ws, proj = make_project(client)
    pid = proj["id"]
    res = _batch(client, pid, [("files", ("dana.vtt", VTT)), ("files", ("bo.txt", TXT))])
    bid = res[0]["batch_id"]
    t_id = res[0]["transcript"]["id"]
    # a highlight made on an imported interview since goes with it
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{t_id}").json()["body"]
    s = body.index("By hand")
    assert client.post(f"/api/v1/projects/{pid}/highlights",
                       json={"transcript_id": t_id, "start_offset": s, "end_offset": s + 7}).status_code == 201

    out = client.post(f"/api/v1/projects/{pid}/imports/{bid}/undo").json()
    assert out["status"] == "undone" and out["report"]["undo"]["interviews"] == 2
    assert _transcripts(client, pid) == []
    r = client.post(f"/api/v1/projects/{pid}/imports/{bid}/undo")
    assert r.status_code == 409 and "already" in r.json()["detail"]

    # each interview can be restored from the bin on its own
    bin_page = client.get(f"/w/{ws['slug']}/bin").text
    assert "dana" in bin_page.lower() and "bo" in bin_page.lower()
    from app.db import SessionLocal
    from app.models import BinItem
    with SessionLocal() as db:
        item = db.query(BinItem).filter(BinItem.workspace_id == uuid.UUID(ws["id"]), BinItem.kind == "transcript",
                                        BinItem.title.ilike("%dana%")).one()
        item_id = item.id
    client.post(f"/w/{ws['slug']}/bin/{item_id}/restore")
    left = _transcripts(client, pid)
    assert len(left) == 1 and left[0]["id"] == t_id
    assert client.get(f"/api/v1/projects/{pid}/highlights").json()


def test_viewer_cannot_undo(client, new_client):
    ws, proj = make_project(client)
    pid = proj["id"]
    bid = _batch(client, pid, [("files", ("dana.vtt", VTT))])[0]["batch_id"]
    viewer = new_client()
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": viewer.email, "role": "viewer"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert viewer.get(f"/api/v1/projects/{pid}/imports").status_code == 200
    assert viewer.post(f"/api/v1/projects/{pid}/imports/{bid}/undo").status_code == 403
    outsider = new_client()
    assert outsider.get(f"/api/v1/projects/{pid}/imports/{bid}").status_code == 404


# --- Dovetail CSV ---------------------------------------------------------------------------------------------------

def _csv(rows, header="Highlight,Tags,Transcript,Start"):
    return (header + "\n" + "\n".join(rows) + "\n").encode()


def _import(client, pid, data, **form):
    return client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv", files={"file": ("h.csv", data)},
                       data=form).json()


def test_dovetail_duplicates_unmatched_reasons_and_times(client):
    _, proj = make_project(client)
    pid = proj["id"]
    _batch(client, pid, [("files", ("dana.vtt", VTT)), ("files", ("bo.txt", TXT))])
    data = _csv(['"By hand, every Friday",Manual work,dana,',
                 '"By hand, every Friday",Manual work,dana,',         # repeated in the file
                 "Chasing late payments,Payments,Call with Bo,00:12",  # source name matches nothing
                 "Something nobody said,Other,dana,"])
    rep = _import(client, pid, data)
    assert rep["created"] == 3 and rep["skipped_duplicates"] == 1 and rep["linked_to_transcript"] == 1
    assert rep["duplicates"][0]["row"] == 2 and "row 1" in rep["duplicates"][0]["message"]
    reasons = {u["row"]: u["reason"] for u in rep["unmatched"]}
    assert "no interview called “Call with Bo”" in reasons[3]
    assert "quote not found in “dana”" in reasons[4]
    assert rep["times_kept"] == 2  # the placed highlight gets its time from the transcript; row 3 from the CSV
    hs = client.get(f"/api/v1/projects/{pid}/highlights").json()
    assert sorted(h["start_ms"] for h in hs if h["start_ms"] is not None) == [5000, 12000]

    # importing the same file again adds nothing, unless asked to
    again = _import(client, pid, data)
    assert again["created"] == 0 and again["skipped_duplicates"] == 4
    assert all(d["message"] == "imported before" for d in again["duplicates"][:1])
    copies = _import(client, pid, data, allow_duplicates="true")
    assert copies["created"] == 4 and all(d["added_anyway"] for d in copies["duplicates"])
    assert len(client.get(f"/api/v1/projects/{pid}/highlights").json()) == 7


def test_dovetail_source_map_places_unclear_highlights(client):
    _, proj = make_project(client)
    pid = proj["id"]
    res = _batch(client, pid, [("files", ("bo.txt", TXT))])
    bo = res[0]["transcript"]["id"]
    data = _csv(["Chasing late payments,Payments,Call with Bo,"])
    preview = _import(client, pid, data, dry_run="true")
    assert preview["unlinked"] == 1 and preview["sources"][0]["name"] == "Call with Bo"
    assert preview["sources"][0]["placed"] == 0
    rep = _import(client, pid, data, source_map=json.dumps({"Call with Bo": bo}))
    assert rep["linked_to_transcript"] == 1 and rep["sources"][0]["chosen"] is True
    assert rep["sources"][0]["transcript_id"] == bo
    bad = client.post(f"/api/v1/projects/{pid}/imports/dovetail-csv", files={"file": ("h.csv", data)},
                      data={"source_map": "[1]"})
    assert bad.status_code == 422


def test_undo_a_dovetail_import(client):
    _, proj = make_project(client)
    pid = proj["id"]
    _batch(client, pid, [("files", ("bo.txt", TXT))])
    rep = _import(client, pid, _csv(["Chasing late payments,Brand new tag,bo,"]))
    tags = client.get(f"/api/v1/projects/{pid}/highlights").json()[0]["tags"]
    assert [t["name"] for t in tags] == ["Brand new tag"]
    out = client.post(f"/api/v1/projects/{pid}/imports/{rep['batch_id']}/undo").json()
    assert out["report"]["undo"] == {"interviews": 0, "highlights": 1, "tags": 1}
    assert client.get(f"/api/v1/projects/{pid}/highlights").json() == []
    assert len(_transcripts(client, pid)) == 1  # the interview came from another import


# --- web --------------------------------------------------------------------------------------------------------------

def test_web_upload_holds_back_duplicates_until_added_anyway(client):
    pid, p_url = _project_url(client)
    first = client.post(f"{p_url}/transcripts/upload", files=[("files", ("dana.vtt", VTT, "text/vtt"))],
                        follow_redirects=False)
    assert first.headers["location"].startswith(p_url + "?") or first.headers["location"].startswith(p_url)
    r = client.post(f"{p_url}/transcripts/upload", files=[("files", ("dana-again.vtt", VTT, "text/vtt")),
                                                         ("files", ("bo.txt", TXT, "text/plain"))],
                    follow_redirects=False)
    preview_url = r.headers["location"]
    assert "/imports/" in preview_url
    page = client.get(preview_url).text
    assert "Some of this is already here" in page and "Add anyway" in page and "already in this project" in page
    assert 'name="add_0" value="1">' in page and 'name="add_1" value="1" checked>' in page
    assert len(_transcripts(client, pid)) == 1  # nothing added yet

    done = client.post(preview_url + "/confirm", data={"add_0": "1", "add_1": "1"})
    assert "Upload results" in done.text and "Added anyway" in done.text
    assert len(_transcripts(client, pid)) == 3
    # confirming twice adds nothing more
    client.post(preview_url + "/confirm", data={"add_0": "1", "add_1": "1"})
    assert len(_transcripts(client, pid)) == 3


def test_web_preview_can_be_cancelled_and_skips_unticked(client):
    pid, p_url = _project_url(client)
    r = client.post(f"{p_url}/transcripts/upload", files=[("files", ("dana.vtt", VTT, "text/vtt")),
                                                         ("files", ("bo.txt", TXT, "text/plain"))],
                    data={"preview": "1"}, follow_redirects=False)
    url = r.headers["location"]
    page = client.get(url).text
    assert "Check this upload" in page and "Interviewer, Dana" in page and "0:09" in page
    client.post(url + "/cancel")
    assert _transcripts(client, pid) == [] and client.get(url).status_code == 404

    r = client.post(f"{p_url}/transcripts/upload", files=[("files", ("dana.vtt", VTT, "text/vtt")),
                                                         ("files", ("bo.txt", TXT, "text/plain"))],
                    data={"preview": "1"}, follow_redirects=False)
    done = client.post(r.headers["location"] + "/confirm", data={"add_1": "1"}).text
    assert "Not chosen in the preview" in done
    assert [t["title"] for t in _transcripts(client, pid)] == ["Bo"]


def test_web_paste_of_a_duplicate_asks_first(client):
    pid, p_url = _project_url(client)
    client.post(f"{p_url}/transcripts/paste", data={"title": "Bo", "body": TXT.decode()})
    r = client.post(f"{p_url}/transcripts/paste", data={"title": "Bo twice", "body": TXT.decode()},
                    follow_redirects=False)
    assert "/imports/" in r.headers["location"]
    assert "Same text as “Bo”" in client.get(r.headers["location"]).text
    added = client.post(r.headers["location"] + "/confirm", data={"add_0": "1"}, follow_redirects=False)
    assert "/t/" in added.headers["location"]
    assert sorted(t["title"] for t in _transcripts(client, pid)) == ["Bo", "Bo twice"]


def test_web_import_list_report_and_undo(client):
    pid, p_url = _project_url(client)
    client.post(f"{p_url}/transcripts/upload", files=[("files", ("dana.vtt", VTT, "text/vtt")),
                                                     ("files", ("bad.pdf", b"%PDF", "application/pdf"))])
    listing = client.get(f"{p_url}/imports").text
    assert "dana.vtt and 1 more" in listing and "1 interview, 1 failed" in listing
    bid = re.search(rf'href="{p_url}/imports/([0-9a-f-]+)"', listing)[1]
    page = client.get(f"{p_url}/imports/{bid}").text
    assert "Upload results" in page and "bad.pdf" in page and "Undo import" in page
    done = client.post(f"{p_url}/imports/{bid}/undo").text
    assert "Import undone" in done and "recycle bin" in done and "Undo import</button>" not in done
    assert _transcripts(client, pid) == []


def test_web_dovetail_preview_offers_source_matching_and_duplicates(client):
    pid, p_url = _project_url(client)
    res = _batch(client, pid, [("files", ("bo.txt", TXT))])
    bo = res[0]["transcript"]["id"]
    data = _csv(["Chasing late payments,Payments,Call with Bo,"])
    page = client.post(f"{p_url}/import", files={"file": ("h.csv", data)}, data={"dry_run": "1"}).text
    assert "Match sources to interviews" in page and "no interview called" in page
    assert 'name="srcname_1" value="Call with Bo"' in page and f'<option value="{bo}">Bo</option>' in page
    carried = re.search(r'name="carried" value="([^"]+)"', page)[1]
    again = client.post(f"{p_url}/import", data={"carried": carried, "filename": "h.csv", "dry_run": "1",
                                                 "srcname_1": "Call with Bo", "srcmap_1": bo}).text
    assert "<strong>1</strong> placed in a transcript" in again and f'<option value="{bo}" selected>' in again
    done = client.post(f"{p_url}/import", data={"carried": carried, "filename": "h.csv",
                                                "srcname_1": "Call with Bo", "srcmap_1": bo})
    assert "Import done" in done.text and "<strong>1</strong> placed in a transcript" in done.text
    dup = client.post(f"{p_url}/import", data={"carried": carried, "filename": "h.csv", "dry_run": "1",
                                               "srcname_1": "Call with Bo", "srcmap_1": bo}).text
    assert "Include highlights already here" in dup and "imported before" in dup

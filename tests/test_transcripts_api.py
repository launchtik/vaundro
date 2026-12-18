from tests.helpers import make_docx, make_project


def test_batch_upload_reports_each_file(client):
    _, proj = make_project(client)
    files = [
        ("files", ("a.srt", b"1\n00:00:01,000 --> 00:00:02,000\nKim: Hi\n", "application/x-subrip")),
        ("files", ("b.docx", make_docx(["Lee: Hello", "Interviewer: Hi Lee"]), "application/octet-stream")),
        ("files", ("c.pdf", b"%PDF-1.4", "application/pdf")),
    ]
    r = client.post(f"/api/v1/projects/{proj['id']}/transcripts/upload-batch", files=files)
    assert r.status_code == 200, r.text
    res = r.json()
    assert [x["ok"] for x in res] == [True, True, False]
    assert res[0]["format"] == "srt" and res[1]["transcript"]["participant"] == "Lee"
    assert "not supported" in res[2]["error"]
    assert len(client.get(f"/api/v1/projects/{proj['id']}/transcripts").json()) == 2


def test_paste_parses_structure_unless_disabled(client):
    _, proj = make_project(client)
    pid = proj["id"]
    raw = "Interviewer: How do you share findings?\nNoor: Slides, every Friday."
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Noor", "body": raw}).json()
    assert t["segments"][1]["speaker"] == "Noor" and t["participant"] == "Noor"
    t2 = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "raw", "body": raw, "parse": False,
                                                                     "allow_duplicate": True}).json()
    assert t2["segments"] is None


def test_edit_and_delete_transcript_cascades_highlights(client):
    _, proj = make_project(client)
    pid = proj["id"]
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "x", "body": "hello world"}).json()
    client.post(f"/api/v1/projects/{pid}/highlights", json={"transcript_id": t["id"], "start_offset": 0, "end_offset": 5})
    r = client.patch(f"/api/v1/projects/{pid}/transcripts/{t['id']}",
                     json={"title": "Call with Ola", "participant": "Ola", "interview_date": "2026-12-01"})
    assert r.json()["title"] == "Call with Ola" and r.json()["interview_date"] == "2026-12-01"
    assert client.delete(f"/api/v1/projects/{pid}/transcripts/{t['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{pid}/highlights").json() == []
    assert client.get(f"/api/v1/projects/{pid}/transcripts/{t['id']}").status_code == 404


def test_highlight_selection_is_trimmed_and_timed(client):
    _, proj = make_project(client)
    pid = proj["id"]
    vtt = b"WEBVTT\n\n00:00:05.000 --> 00:00:09.000\n<v Rae>Tagging takes forever.\n"
    t = client.post(f"/api/v1/projects/{pid}/transcripts/upload", files={"file": ("r.vtt", vtt)}).json()
    start = t["body"].index("Tagging") - 1  # includes the leading space
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": t["id"], "start_offset": start, "end_offset": len(t["body"])}).json()
    assert h["text"] == "Tagging takes forever." and h["start_ms"] == 5000

"""Uploading recordings, the transcription queue and correcting transcripts.

The speech models aren't run here (tests/test_transcription_quality.py does that): a fake
transcriber stands in, so these tests need no speech libraries.
"""
import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text

from app.config import get_settings
from app.db import SessionLocal
from app.models import Highlight, Transcript, TranscriptionJob
from app.transcription import engine, jobs, routes
from app.transcription.engine import Part, Result, TranscriptionError
from tests.helpers import make_project


@pytest.fixture(autouse=True)
def empty_queue(app):
    """Each test starts with no waiting recordings (the worker takes the oldest, whatever the project)."""
    with SessionLocal() as db:
        db.execute(text("DELETE FROM transcription_jobs"))
        db.commit()


@pytest.fixture
def tx_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "transcribe", "worker")
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0] * 16000)
    yield


class FakeTranscriber:
    def __init__(self, parts=None, error=None, during=None):
        self.parts, self.error, self.during, self.calls = parts, error, during, []

    def transcribe(self, audio, on_progress=None, num_speakers=None):
        self.calls.append(num_speakers)
        on_progress("speakers", 0.5)
        if self.during:
            self.during()
        on_progress("words", 1.0)
        if self.error:
            raise self.error
        return Result(parts=self.parts or PARTS, duration_s=12.0, model="fake", language="en", speakers=2)


PARTS = [
    Part(0, 2500, "Speaker 1", "How do you share findings?", 0.97),
    Part(3000, 6000, "Speaker 2", "Mostly in slides on Friday.", 0.62, low_words=[(10, 16)], flags=["low_confidence"]),
    Part(6100, 9000, "Speaker 2", "Nobody reads them though.", 0.95),
    Part(9500, 12000, "Speaker 1", "Why not?", None, flags=["too_few_words"]),
]


def _worker(fake):
    return jobs.Worker(transcriber_factory=lambda model, language: fake, worker_id="test-worker")


def _upload(client, pid, name="call with ola.m4a", data=b"\x00" * 5000, **form):
    return client.post(f"/p/{pid}/recordings", files={"file": (name, data, "audio/mp4")}, data=form,
                       follow_redirects=False)


def _job(job_id):
    with SessionLocal() as db:
        return db.get(TranscriptionJob, job_id)


def _audio_pieces(job_id):
    with SessionLocal() as db:
        return db.scalar(text("SELECT count(*) FROM transcription_audio WHERE job_id = :j"), {"j": job_id})


def test_upload_is_refused_when_transcription_is_off(client):
    _, proj = make_project(client)
    r = _upload(client, proj["id"])
    assert r.status_code == 303 and "off+on+this+server" in r.headers["location"].replace("%20", "+")
    page = client.get(f"/p/{proj['id']}").text
    assert "Transcribe a recording" not in page
    assert client.post(f"/api/v1/projects/{proj['id']}/recordings",
                       files={"file": ("a.mp3", b"x")}).status_code == 403


def test_add_boxes_open_one_at_a_time(client, tx_on):
    """The ways to add interviews share one <details name>, so opening one closes the others."""
    _, proj = make_project(client)
    page = client.get(f"/p/{proj['id']}").text
    named = re.findall(r'<details class="panel" name="add-interview"[^>]*>\s*<summary>([^<]+)</summary>', page)
    assert named == ["Upload transcripts", "Transcribe a recording", "Paste a transcript", "Import from Dovetail"]
    # the Column names box inside the Dovetail form is not part of the group, so it can open with its form
    assert len(re.findall(r'name="add-interview"', page)) == 4
    # only one starts open (Upload, while the project is empty)
    assert len(re.findall(r'name="add-interview"\s+open', page)) == 1
    # accordion.js slides them: the open one closes while the picked one opens
    assert re.search(r'<script src="/static/accordion\.js\?v=\w+" defer>', page)


def test_upload_queue_and_worker_make_a_transcript(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    page = client.get(f"/p/{pid}").text
    assert "Transcribe a recording" in page and "Nothing is transcribing on this server right now" in page
    r = _upload(client, pid, data=b"\x01" * (jobs.PIECE_BYTES + 10), speakers="2", participant="Ola",
                interview_date="2026-12-01")
    assert r.status_code == 303 and "#recordings" in r.headers["location"]
    listed = client.get(f"/p/{pid}/recordings.json").json()["jobs"]
    assert len(listed) == 1 and listed[0]["status"] == "queued" and listed[0]["title"] == "Call With Ola"
    job_id = listed[0]["id"]
    assert _audio_pieces(job_id) == 2  # stored in pieces
    page = client.get(f"/p/{pid}").text
    assert "Waiting for its turn" in page and "recordings.js" in page

    fake = FakeTranscriber()
    assert _worker(fake).run_once() is True
    assert fake.calls == [2]
    job = _job(job_id)
    assert job.status == "done" and job.progress == 1.0 and job.duration_s == 12.0
    assert _audio_pieces(job_id) == 0  # the recording is gone once the transcript exists
    assert client.get(f"/p/{pid}/recordings.json").json()["jobs"] == []

    t = client.get(f"/api/v1/projects/{pid}/transcripts/{job.transcript_id}").json()
    assert t["source"] == "audio" and t["source_ref"] == "call with ola.m4a" and t["participant"] == "Ola"
    assert t["body"] == ("Speaker 1: How do you share findings?\n"
                         "Speaker 2: Mostly in slides on Friday. Nobody reads them though.\n"
                         "Speaker 1: Why not?")
    seg = t["segments"][1]
    assert seg["start_ms"] == 3000 and seg["end_ms"] == 9000 and len(seg["parts"]) == 2
    assert seg["parts"][0]["low"] == [[10, 16]] and seg["parts"][0]["flags"] == ["low_confidence"]
    assert seg["parts"][1]["at"] == len("Mostly in slides on Friday.") + 1
    assert _worker(fake).run_once() is False  # nothing left


def test_transcript_page_marks_what_to_check(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    _worker(FakeTranscriber()).run_once()
    tid = client.get(f"/api/v1/projects/{pid}/transcripts").json()[0]["id"]
    page = client.get(f"/p/{pid}/t/{tid}").text
    assert "2 parts of this recording may be transcribed wrong" in page
    assert re.search(r'<span class="[^"]*\bunsure\b[^"]*"[^>]*>slides</span>', page)
    assert 'class="check" title="The speech model was unsure of this part."' in page
    assert f'/p/{pid}/t/{tid}/correct?check=1' in page
    # the reader's text nodes still add up to the body, so selections map to offsets
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()["body"]
    reader = page.split('id="body"', 1)[1].split(">", 1)[1].split("</div>", 1)[0]
    import html
    assert html.unescape(re.sub(r"<[^>]+>", "", reader)) == body


def test_highlight_in_a_long_turn_gets_its_sentence_time(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    _worker(FakeTranscriber()).run_once()
    t = client.get(f"/api/v1/projects/{pid}/transcripts").json()[0]
    body = client.get(f"/api/v1/projects/{pid}/transcripts/{t['id']}").json()["body"]
    s = body.index("Nobody")
    h = client.post(f"/api/v1/projects/{pid}/highlights",
                    json={"transcript_id": t["id"], "start_offset": s, "end_offset": s + 6}).json()
    assert h["start_ms"] == 6100


def test_failed_recording_shows_why_and_can_be_dismissed(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid, name="silence.wav")
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    _worker(FakeTranscriber(error=TranscriptionError("This file has no sound track."))).run_once()
    job = _job(job_id)
    assert job.status == "failed" and job.error == "This file has no sound track."
    assert _audio_pieces(job_id) == 0
    page = client.get(f"/p/{pid}").text
    assert "Couldn't transcribe silence.wav. This file has no sound track." in page and "Dismiss" in page
    r = client.post(f"/p/{pid}/recordings/{job_id}/remove", follow_redirects=False)
    assert r.status_code == 303 and _job(job_id) is None


def test_unexpected_error_is_not_shown_raw(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    w = _worker(FakeTranscriber(error=RuntimeError("onnxruntime: secret internal detail")))
    w.run_once()
    job = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]
    assert job["status"] == "queued" and not job["error"]       # the server's fault: tried again first
    assert _audio_pieces(job["id"]) > 0                          # with the recording it already has
    w.run_once()
    job = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]
    assert job["status"] == "failed"
    assert "secret" not in job["error"] and "server log" in job["error"]
    row = _job(job["id"])
    assert row.server_fault and row.retried_at is not None and row.attempts == 2
    assert _audio_pieces(job["id"]) == 0


def test_an_error_about_the_file_is_not_retried(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    _worker(FakeTranscriber(error=TranscriptionError("This file has no sound track."))).run_once()
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    row = _job(job_id)
    assert row.status == "failed" and row.attempts == 1 and not row.server_fault and row.retried_at is None


def test_a_crash_then_success_finishes(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    fake = FakeTranscriber(error=MemoryError())
    w = _worker(fake)
    w.run_once()
    fake.error = None
    w.run_once()
    row = _job(job_id)
    assert row.status == "done" and row.transcript_id and row.retried_at is not None and not row.server_fault


def test_no_speech_fails_clearly(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    _worker(FakeTranscriber(parts=[Part(0, 1000, None, "  ")])).run_once()
    assert client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["error"] == "No speech was found in this recording."


def test_stopping_a_running_recording(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]

    def stop():  # the person presses Stop while the worker is busy
        assert client.post(f"/p/{pid}/recordings/{job_id}/remove", follow_redirects=False).status_code == 303

    _worker(FakeTranscriber(during=stop)).run_once()
    assert _job(job_id) is None
    assert client.get(f"/api/v1/projects/{pid}/transcripts").json() == []


def test_stale_jobs_are_retried_then_failed(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    with SessionLocal() as db:  # a worker took it and died
        db.execute(text("UPDATE transcription_jobs SET status='running', attempts=1, "
                        "heartbeat_at = now() - interval '1 hour' WHERE id = :j"), {"j": job_id})
        db.commit()
    w = _worker(FakeTranscriber())
    with SessionLocal() as db:
        w._requeue_stale(db)
    assert _job(job_id).status == "queued" and _job(job_id).retried_at is not None
    with SessionLocal() as db:
        db.execute(text("UPDATE transcription_jobs SET status='running', attempts=2, "
                        "heartbeat_at = now() - interval '1 hour' WHERE id = :j"), {"j": job_id})
        db.commit()
        w._requeue_stale(db)
    job = _job(job_id)
    assert job.status == "failed" and "stopped twice" in job.error and _audio_pieces(job_id) == 0
    assert job.server_fault


def test_worker_frees_its_model_when_idle_and_reloads_it(client, tx_on, monkeypatch):
    _, proj = make_project(client)
    now = [1000.0]
    loads = []

    def factory(model, language):
        loads.append(model)
        return FakeTranscriber()

    w = jobs.Worker(transcriber_factory=factory, worker_id="test-worker", clock=lambda: now[0])
    monkeypatch.setattr(get_settings(), "transcribe_idle_unload_minutes", 5)
    _upload(client, proj["id"])
    assert w.run_once() is True and len(loads) == 1 and w._transcribers

    now[0] += 4 * 60  # still within five idle minutes: kept
    assert w.run_once() is False and w._transcribers
    now[0] += 61  # past them: freed
    assert w.run_once() is False and not w._transcribers

    _upload(client, proj["id"], name="second.m4a")  # the next recording loads it again
    assert w.run_once() is True and len(loads) == 2 and w._transcribers

    monkeypatch.setattr(get_settings(), "transcribe_idle_unload_minutes", 0)  # 0 keeps it loaded
    now[0] += 24 * 3600
    assert w.run_once() is False and w._transcribers


def test_worker_check_in_shows_on_the_form(client, tx_on):
    _, proj = make_project(client)
    _worker(FakeTranscriber()).run_once()  # checks in even with nothing to do
    assert "Nothing is transcribing" not in client.get(f"/p/{proj['id']}").text


def test_upload_limits(client, tx_on, monkeypatch):
    _, proj = make_project(client)
    pid = proj["id"]
    monkeypatch.setattr(get_settings(), "transcribe_max_upload_mb", 0)
    r = _upload(client, pid)
    assert "larger+than+0+MB" in r.headers["location"].replace("%20", "+")
    monkeypatch.setattr(get_settings(), "transcribe_max_upload_mb", 5)
    assert "Number+of+speakers" in _upload(client, pid, speakers="40").headers["location"].replace("%20", "+")
    assert "Unknown+language" in _upload(client, pid, language="xx").headers["location"].replace("%20", "+")
    assert "empty" in _upload(client, pid, data=b"").headers["location"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(TranscriptionJob)
                         .where(TranscriptionJob.project_id == pid)) == 0


def test_upload_limit_defaults(monkeypatch):
    """app.vaundro.com sits behind Cloudflare, which refuses requests over 100 MiB; self-hosted servers keep 500
    MB, and the setting still wins on either."""
    s = get_settings()
    monkeypatch.setattr(s, "transcribe_max_upload_mb", None)
    monkeypatch.setattr(s, "hosted", False)
    assert jobs.max_upload_mb() == 500
    monkeypatch.setattr(s, "hosted", True)
    assert jobs.max_upload_mb() == 100
    # the largest accepted request, with the form's other fields, still gets through Cloudflare
    assert jobs.max_upload_bytes() + routes.FORM_SLACK_BYTES < 104_857_600
    assert "just the audio" in jobs.too_big_message()
    monkeypatch.setattr(s, "transcribe_max_upload_mb", 2000)
    assert jobs.max_upload_mb() == 2000


def test_roles_for_recordings(client, new_client, tx_on):
    ws, proj = make_project(client)
    pid = proj["id"]
    outsider = new_client()
    assert _upload(outsider, pid).status_code == 404
    assert outsider.get(f"/p/{pid}/recordings.json").status_code == 404
    viewer = new_client()
    from app import cli
    cli.main(["add-member", ws["slug"], viewer.email, "--role", "viewer"])
    assert _upload(viewer, pid).status_code == 403
    assert viewer.get(f"/p/{pid}/recordings.json").status_code == 200
    _upload(client, pid)
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    assert viewer.post(f"/p/{pid}/recordings/{job_id}/remove", follow_redirects=False).status_code == 403
    assert "Transcribe a recording" not in viewer.get(f"/p/{pid}").text


def test_recordings_api(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    r = client.post(f"/api/v1/projects/{pid}/recordings", files={"file": ("standup.mp3", b"\x00" * 100)},
                    data={"title": "Standup", "language": "ko"})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["status"] == "queued" and job["title"] == "Standup"
    assert [j["id"] for j in client.get(f"/api/v1/projects/{pid}/recordings").json()] == [job["id"]]
    _worker(FakeTranscriber()).run_once()
    done = client.get(f"/api/v1/projects/{pid}/recordings/{job['id']}").json()
    assert done["status"] == "done" and done["transcript_id"]
    assert client.delete(f"/api/v1/projects/{pid}/recordings/{job['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{pid}/recordings/{job['id']}").status_code == 404


def test_other_posts_are_stopped_past_their_limit(client, monkeypatch):
    """Transcript uploads and every other post: stopped once they send more than the limit, so a huge body never
    fills the disk (the form parser keeps it there before the route or its sign-in check runs)."""
    _, proj = make_project(client)
    pid = proj["id"]
    monkeypatch.setattr(routes, "OTHER_MAX_BYTES", 1024 * 1024)
    big = b"x" * (2 * 1024 * 1024)
    r = client.post(f"/api/v1/projects/{pid}/transcripts/upload", files={"file": ("a.txt", big)})
    assert r.status_code == 413 and "too large" in r.json()["detail"]
    r = client.post(f"/api/v1/projects/{pid}/transcripts/upload", files={"file": ("a.txt", b"Ana: hello there")})
    assert r.status_code == 201, r.text


def test_upload_over_the_limit_is_refused_before_it_is_read(client, tx_on, monkeypatch):
    """The form parser stores the whole upload on disk before the route runs, so the limit has to be checked
    before that: a file of any size was written to the server's disk first and refused only afterwards."""
    _, proj = make_project(client)
    pid = proj["id"]
    monkeypatch.setattr(get_settings(), "transcribe_max_upload_mb", 1)

    big = b"\x00" * (3 * 1024 * 1024)
    r = _upload(client, pid, name="long call.mp3", data=big)
    assert r.status_code == 303 and "#recordings" in r.headers["location"]
    assert "larger+than+1+MB" in r.headers["location"].replace("%20", "+")
    r = client.post(f"/api/v1/projects/{pid}/recordings", files={"file": ("a.mp3", big)})
    assert r.status_code == 413 and "larger than 1 MB" in r.json()["detail"] and "just the audio" in r.json()["detail"]

    def chunked():  # no Content-Length: stopped once more than the limit has come in
        yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.mp3"\r\n\r\n'
        for _ in range(4):
            yield b"\x00" * (1024 * 1024)
        yield b"\r\n--b--\r\n"

    r = client.post(f"/api/v1/projects/{pid}/recordings", content=chunked(),
                    headers={"content-type": "multipart/form-data; boundary=b"})
    assert r.status_code == 413
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(TranscriptionJob)
                         .where(TranscriptionJob.project_id == pid)) == 0
    # under the limit it goes through as before
    assert _upload(client, pid, data=b"\x01" * 1000).status_code == 303
    assert len(client.get(f"/p/{pid}/recordings.json").json()["jobs"]) == 1


def test_a_cut_off_upload_does_not_show_as_uploading_forever(client, tx_on):
    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    w = _worker(FakeTranscriber())
    with SessionLocal() as db:  # the server restarted while the file was being stored
        db.execute(text("UPDATE transcription_jobs SET status='uploading' WHERE id = :j"), {"j": job_id})
        db.commit()
        w._requeue_stale(db)
    assert _job(job_id).status == "uploading"  # a recent one may still be storing
    with SessionLocal() as db:
        db.execute(text("UPDATE transcription_jobs SET created_at = now() - interval '2 hours' WHERE id = :j"),
                   {"j": job_id})
        db.commit()
        w._requeue_stale(db)
    job = _job(job_id)
    assert job.status == "failed" and "didn't finish" in job.error and _audio_pieces(job_id) == 0


def test_a_model_that_cant_be_downloaded_is_explained(client, tx_on):
    from app.transcription import models as mdl

    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)

    def factory(model, language):
        raise mdl.ModelUnavailable("parakeet-v3: download does not match its pinned SHA-256")

    w = jobs.Worker(transcriber_factory=factory, worker_id="test-worker")
    w.run_once()  # a download can fail once and work the next time: tried again first
    w.run_once()
    err = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["error"]
    assert err == jobs.MODEL_UNAVAILABLE and "SHA" not in err


def test_model_download_failures_are_model_unavailable(tmp_path, monkeypatch):
    from app.transcription import models as mdl

    blob = tmp_path / "vad.onnx"
    blob.write_bytes(b"not the pinned file")
    spec = mdl.ModelSpec(name="test-vad", url=blob.as_uri(), sha256="0" * 64, size_mb=1, files={"model": ""})
    monkeypatch.setitem(mdl.MODELS, "test-vad", spec)
    with pytest.raises(mdl.ModelUnavailable, match="pinned SHA-256"):
        mdl.ensure_model("test-vad", str(tmp_path / "models"))
    monkeypatch.setitem(mdl.MODELS, "test-vad", mdl.ModelSpec(
        name="test-vad", url=(tmp_path / "gone.onnx").as_uri(), sha256="0" * 64, size_mb=1, files={"model": ""}))
    with pytest.raises(mdl.ModelUnavailable, match="couldn't download"):
        mdl.ensure_model("test-vad", str(tmp_path / "models"))
    assert not mdl.is_downloaded("test-vad", str(tmp_path / "models"))


def test_first_recording_shows_the_model_download(client, tx_on, monkeypatch):
    """A new server's first recording downloads half a gigabyte or more of model files before anything else."""
    from app.transcription import models as mdl

    _, proj = make_project(client)
    pid = proj["id"]
    _upload(client, pid)
    job_id = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["id"]
    have = {"silero-vad"}
    monkeypatch.setattr(mdl, "is_downloaded", lambda name, d: name in have)
    seen = []

    def fake_ensure(name, d, on_progress=None):
        on_progress(0.5)
        seen.append((name, _job(job_id).stage))
        if name == "speaker-embedding":
            page = client.get(f"/p/{pid}").text
            assert "Downloading the speech model (only the first time)</span>" in page
            assert client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["stage_text"].startswith("Downloading")
        on_progress(1.0)
        have.add(name)

    monkeypatch.setattr(mdl, "ensure_model", fake_ensure)
    w = jobs.Worker(transcriber_factory=lambda model, language: FakeTranscriber(), worker_id="test-worker")
    w.transcriber_factory = jobs._real_transcriber  # downloads happen only for the real models
    monkeypatch.setattr(w, "_transcriber", lambda model, language: FakeTranscriber())
    assert w.run_once()
    assert [n for n, _ in seen] == [get_settings().transcribe_model, "pyannote-seg-3.0", "speaker-embedding"]
    assert {st for _, st in seen} == {"download"}
    assert _job(job_id).status == "done"


def test_demo_blocks_recording_uploads():
    from app import demo_mode
    assert demo_mode.blocked("POST", "/p/abc/recordings")
    assert not demo_mode.blocked("POST", "/p/abc/t/def/lines/0")


# --- correcting ---------------------------------------------------------------------------

def _transcribed(client):
    _, proj = make_project(client)
    pid = proj["id"]
    old = get_settings().transcribe
    get_settings().transcribe = "worker"
    try:
        _upload(client, pid)
        _worker(FakeTranscriber()).run_once()
    finally:
        get_settings().transcribe = old
    tid = client.get(f"/api/v1/projects/{pid}/transcripts").json()[0]["id"]
    return pid, tid


def _body(client, pid, tid):
    return client.get(f"/api/v1/projects/{pid}/transcripts/{tid}").json()


def _hl(client, pid, tid, quote):
    body = _body(client, pid, tid)["body"]
    s = body.index(quote)
    return client.post(f"/api/v1/projects/{pid}/highlights",
                       json={"transcript_id": tid, "start_offset": s, "end_offset": s + len(quote)}).json()["id"]


def _highlight(hid):
    with SessionLocal() as db:
        return db.get(Highlight, hid)


def test_correct_page_lists_lines_to_check(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    page = client.get(f"/p/{pid}/t/{tid}/correct").text
    assert page.count('<li id="line-') == 3 and page.count('class="line needs-check"') == 2
    assert "Hard to make out: <mark>slides</mark>" in page
    assert "Show only the 2 to check" in page
    only = client.get(f"/p/{pid}/t/{tid}/correct?check=1").text
    assert only.count('<li id="line-') == 2 and "Show all 3 lines" in only
    assert '<details class="panel speakers-panel" open>' in page  # unnamed voices: the rename box starts open


def test_correcting_a_line_keeps_highlights_on_their_words(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    h_before = _hl(client, pid, tid, "Nobody reads them")
    h_inside = _hl(client, pid, tid, "slides on Friday")
    h_after = _hl(client, pid, tid, "Why not?")
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in a slide deck on Fridays. Nobody reads them though.",
                                                       "speaker": "Speaker 2"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#line-1")
    t = _body(client, pid, tid)
    assert t["body"].splitlines()[1] == "Speaker 2: Mostly in a slide deck on Fridays. Nobody reads them though."
    assert _highlight(h_before).text == "Nobody reads them"
    assert _highlight(h_after).text == "Why not?"
    assert _highlight(h_inside).text == "slide deck on Fridays"  # the edited words, re-read from the new body
    for hid in (h_before, h_inside, h_after):
        h = _highlight(hid)
        assert t["body"][h.start_offset:h.end_offset] == h.text
    seg = t["segments"][1]
    assert seg["edited"] and seg["parts"][0]["flags"] == [] and seg["parts"][0]["checked"]
    assert seg["parts"][1]["start_ms"] == 6100  # untouched sentence keeps its time
    assert "needs-check" not in client.get(f"/p/{pid}/t/{tid}/correct").text.split('id="line-1"')[1].split("</li>")[0]
    # the new words are searchable
    hits = client.get(f"/api/v1/projects/{pid}/search", params={"q": "deck"}).json()
    assert any(h.get("transcript_id") == tid for h in hits)


def test_saving_an_unchanged_line_marks_it_checked(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    client.post(f"/p/{pid}/t/{tid}/lines/2", data={"text": "Why not?", "speaker": "Speaker 1"})
    assert _body(client, pid, tid)["segments"][2]["parts"][0]["flags"] == []
    page = client.get(f"/p/{pid}/t/{tid}").text
    assert "1 part of this recording may be transcribed wrong" in page


def test_deleting_highlighted_words_unpins_the_highlight(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "Nobody reads them though.")
    client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in slides on Friday.", "speaker": "Speaker 2"})
    h = _highlight(hid)
    assert h.start_offset is None and h.text == "Nobody reads them though."  # the quote is kept


def test_highlights_that_take_in_a_speaker_name_stay_put(client, monkeypatch):
    """A whole line selected in the reader starts with its "Speaker 2: " label. Correcting any line moved such
    highlights: the label was cut off, a highlight of just the label was unpinned, and one that ended inside
    the next line's label grew into its words."""
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    whole = _hl(client, pid, tid, "Speaker 1: Why not?")
    label = _hl(client, pid, tid, "Speaker 2:")
    across = _hl(client, pid, tid, "them though.\nSpeaker 1:")
    first = _hl(client, pid, tid, "Speaker 1: How do you")
    r = client.post(f"/p/{pid}/t/{tid}/lines/0", data={"text": "So how do you share findings?", "speaker": "Speaker 1"})
    # only the highlight whose own words changed is mentioned
    assert "A highlight on these words now reads “Speaker 1: So how do you”." in r.text
    body = _body(client, pid, tid)["body"]
    assert _highlight(whole).text == "Speaker 1: Why not?"
    assert _highlight(label).text == "Speaker 2:"
    assert _highlight(across).text == "them though.\nSpeaker 1:"
    assert _highlight(first).text == "Speaker 1: So how do you"  # the new word is inside it
    for hid in (whole, label, across, first):
        h = _highlight(hid)
        assert body[h.start_offset:h.end_offset] == h.text
    # renaming carries the new name into a highlight that starts with the old one
    client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Speaker 1", "new": "Researcher"})
    assert _highlight(whole).text == "Researcher: Why not?"
    # a highlight of just a speaker's name follows the new name; it is not taken for other words
    client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Speaker 2", "new": "Ana"})
    assert _highlight(label).text == "Ana:" and _highlight(label).start_offset is not None
    client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": _body(client, pid, tid)["body"].splitlines()[1][5:],
                                                  "speaker": "Bo"})
    assert _highlight(label).text == "Bo:"


def test_correcting_highlighted_words_says_what_became_of_the_highlight(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    _hl(client, pid, tid, "slides on Friday")
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in slides on Fridays. Nobody reads them though.",
                                                       "speaker": "Speaker 2"})
    assert "A highlight on these words now reads “slides on Fridays”." in r.text
    _hl(client, pid, tid, "Nobody reads them though.")
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in slides on Fridays.", "speaker": "Speaker 2"})
    assert "The words of the highlight “Nobody reads them though.” were removed" in r.text
    assert "still listed with this interview&#39;s highlights" in r.text


def test_line_map_keeps_unchanged_words_in_place():
    from app.transcription.correct import _Map

    def moved(old, new, quote, nth=0):
        a = -1
        for _ in range(nth + 1):
            a = old.index(quote, a + 1)
        m = _Map(old, new)
        return new[m.pos(a, "start"):m.pos(a + len(quote), "end")]

    # repeated words next to an edit: a character diff lined these up with the wrong copy
    assert moved("I think think team that's really", "I think team team that's really", "that's") == "that's"
    assert moved("no no we said no", "no we said no", "said no") == "said no"
    assert moved("the 😀 plan works", "a 😀 plan really works", "plan") == "plan"
    assert moved("Friday on Friday", "Fridays on Friday", "Friday", nth=1) == "Friday"
    # an end right before the words stays there (it went to the end of the line)
    m = _Map("Why not?", "Why not then?")
    assert m.pos(0, "end") == 0 and m.pos(0, "start") == 0
    assert _Map("not?", "So, not?").pos(0, "start") == 4


def test_other_words_in_place_of_a_highlight_unpin_it_instead_of_moving_it(client, monkeypatch):
    """QC B3: rewriting a highlighted passage with unrelated words moved the highlight onto those words (a letter
    diff lined up stray single letters), and its quote was overwritten. Putting the line back then pinned it on
    other words again. The quote must be kept, unpinned, and come back to its words when they come back."""
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "slides on Friday")
    other = _hl(client, pid, tid, "Why not?")
    original = _body(client, pid, tid)["body"].splitlines()[1].split(": ", 1)[1]
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "<script>alert(1)</script> fine", "speaker": "Speaker 2"})
    h = _highlight(hid)
    assert h.start_offset is None and h.end_offset is None and h.text == "slides on Friday"
    assert "The words of the highlight “slides on Friday” were removed or replaced" in r.text
    assert _highlight(other).text == "Why not?"
    # the line put back: the highlight is on its own words again
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": original, "speaker": "Speaker 2"})
    body = _body(client, pid, tid)["body"]
    h = _highlight(hid)
    assert h.text == "slides on Friday" and body[h.start_offset:h.end_offset] == "slides on Friday"
    assert "The highlight “slides on Friday” points at its words in this line again." in r.text
    o = _highlight(other)
    assert body[o.start_offset:o.end_offset] == o.text == "Why not?"


def test_a_corrected_word_is_still_followed_but_unrelated_words_are_not(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "slides on Friday")
    client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in slots on Friday. Nobody reads them though.",
                                                  "speaker": "Speaker 2"})
    assert _highlight(hid).text == "slots on Friday"  # a misheard word fixed: the highlight follows it
    client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in emails. Nobody reads them though.",
                                                  "speaker": "Speaker 2"})
    h = _highlight(hid)
    assert h.start_offset is None and h.text == "slots on Friday"  # other words: the quote is kept as it was


def test_words_moved_within_a_line_keep_their_highlight(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "Nobody reads them though.")
    r = client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Nobody reads them though. Mostly in slides on Friday.",
                                                       "speaker": "Speaker 2"})
    body = _body(client, pid, tid)["body"]
    h = _highlight(hid)
    assert h.start_offset is not None and body[h.start_offset:h.end_offset] == "Nobody reads them though."
    assert "removed" not in r.text


def test_a_lost_quote_is_not_pinned_where_it_shows_up_twice(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "Nobody reads them")
    client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Mostly in slides on Friday.", "speaker": "Speaker 2"})
    client.post(f"/p/{pid}/t/{tid}/lines/1", data={"text": "Nobody reads them. Really, nobody reads them.",
                                                  "speaker": "Speaker 2"})
    assert _highlight(hid).start_offset is None  # which copy was meant can't be told


def test_alike_tells_corrections_from_other_words():
    from app.transcription.correct import _alike

    for a, b in [("forty dollars", "fourteen dollars"), ("slides", "a slide deck"), ("their", "there"),
                 ("배송비가 문제예요", "배송비가 문제에요"), ("bank sync failed", "bank sink failed")]:
        assert _alike(a, b), (a, b)
    for a, b in [("bank sync failed", "<script>alert(1)</script> fine"), ("bank sync failed", "export broke"),
                 ("bank sync failed", "different words here"), ("bank sync failed on Friday", "export broke on Monday")]:
        assert not _alike(a, b), (a, b)


def test_two_corrections_at_once_both_count(client, monkeypatch):
    """Saves of two lines at the same moment: the second waits for the first, so neither edit is lost and the
    highlights move once per edit."""
    import threading

    from app.transcription import correct

    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "Why not?")
    first = SessionLocal()
    correct.edit_line(first, first.get(Transcript, tid), 0, "So how do you share findings today?", "Speaker 1")
    done = threading.Event()

    def second():
        with SessionLocal() as db:
            correct.edit_line(db, db.get(Transcript, tid), 1, "Mostly in slides. Nobody reads them though.", "Speaker 2")
            db.commit()
        done.set()

    th = threading.Thread(target=second)
    th.start()
    assert not done.wait(0.5)  # held by the first save's lock
    first.commit()
    first.close()
    th.join(10)
    assert done.is_set()
    body = _body(client, pid, tid)["body"]
    assert body.splitlines()[:2] == ["Speaker 1: So how do you share findings today?",
                                     "Speaker 2: Mostly in slides. Nobody reads them though."]
    h = _highlight(hid)
    assert body[h.start_offset:h.end_offset] == h.text == "Why not?"


def test_rename_speaker_everywhere(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    hid = _hl(client, pid, tid, "Why not?")
    r = client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Speaker 1", "new": "Researcher"}, follow_redirects=False)
    assert "Renamed+Speaker+1+on+2+lines" in r.headers["location"].replace("%20", "+")
    client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Speaker 2", "new": "Ola Nordmann"})
    t = _body(client, pid, tid)
    assert t["body"].startswith("Researcher: How do you share findings?\nOla Nordmann: Mostly")
    h = _highlight(hid)
    assert t["body"][h.start_offset:h.end_offset] == "Why not?"
    assert "Ola Nordmann" in client.get(f"/p/{pid}/t/{tid}").text
    bad = client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Researcher", "new": "a: b"}, follow_redirects=False)
    assert "colon" in bad.headers["location"]


def test_renaming_a_speaker_to_another_speakers_name_joins_them(client, monkeypatch):
    """When one person comes out as two speakers, giving both the same name makes them one."""
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    client.post(f"/p/{pid}/t/{tid}/speakers", data={"old": "Speaker 2", "new": "Speaker 1"})
    with SessionLocal() as db:
        t = db.get(Transcript, tid)
        assert {s["speaker"] for s in t.segments} == {"Speaker 1"}
    page = client.get(f"/p/{pid}/t/{tid}/correct").text
    assert "same name" in page and "correct.js" in page  # saves a line in place


# --- telling speakers apart (no speech models needed) ----------------------------------------

def _voices(per_speaker, *, noise=1.0, channel=0.0, seed=0, dim=192):
    """Fake voice fingerprints (unit vectors) for pieces of speech, as noisy as real ones: with
    noise=1.0 two pieces of one person are about 0.5 alike and two people about 0.1, like
    titanet-small on 1-6 s of real speech. `channel` adds what every piece shares on a phone line
    or a heavily compressed file, which makes everyone sound more alike."""
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(seed)
    base = rng.standard_normal((len(per_speaker), dim))
    shared = rng.standard_normal(dim)
    truth = np.repeat(np.arange(len(per_speaker)), per_speaker)
    rng.shuffle(truth)
    v = (base[truth] + noise * rng.standard_normal((len(truth), dim)) + channel * shared) / np.sqrt(dim)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    seconds = rng.uniform(0.8, 6.0, len(truth))
    return v.astype(np.float32), seconds, truth


def _agrees(labels, truth) -> float:
    """Share of pieces whose group is the one most of their speaker's pieces are in."""
    hits = 0
    for spk in set(truth.tolist()):
        mine = labels[truth == spk]
        hits += max((mine == g).sum() for g in set(mine.tolist()))
    return hits / len(truth)


@pytest.mark.parametrize("people", [1, 2, 3, 4])
def test_noisy_real_voices_are_not_split(people):
    """A real 3-person recording came out as 10 speakers: the old bar (0.6, average linkage) was set
    on synthetic voices and split these fingerprints into 39 groups."""
    v, seconds, truth = _voices([15] * people, channel=0.4, seed=people)
    labels = engine.cluster(v, seconds)
    assert len(set(labels.tolist())) == people
    assert _agrees(labels, truth) >= 0.9


def test_one_person_on_a_phone_line_stays_one_speaker():
    from app.transcription import engine

    for seed in range(5):
        v, seconds, _ = _voices([30], channel=1.0, seed=seed)
        assert len(set(engine.cluster(v, seconds).tolist())) == 1


def test_voices_on_a_phone_line_are_not_joined():
    """On a phone line everyone sounds more alike (here 0.33 between people, 0.66 within): a fixed
    bar would join them into one speaker, so the bar rises with how alike the recording sounds."""
    v, seconds, truth = _voices([15, 15, 15], channel=1.0)
    assert engine.similarity_bar(v) > engine.SAME_SPEAKER_SIMILARITY
    labels = engine.cluster(v, seconds)
    assert len(set(labels.tolist())) == 3
    assert _agrees(labels, truth) >= 0.9


def test_a_short_odd_piece_joins_the_nearest_voice():
    """A cough or a laugh can sound like nobody else in the recording. Less than 10% of the speech
    (at least 3 s) is not counted as a speaker of its own."""
    np = pytest.importorskip("numpy")
    v, seconds, truth = _voices([12, 12])
    odd = np.random.default_rng(9).standard_normal((1, v.shape[1])).astype(np.float32)
    v = np.vstack([v, odd / np.linalg.norm(odd)])
    seconds = np.append(seconds, 2.5)
    assert len(set(engine.cluster(v, seconds).tolist())) == 2


def test_a_voice_heard_only_once_joins_the_nearest_voice():
    from app.transcription import engine

    v, seconds, truth = _voices([15, 15, 1], seed=4)
    seconds[truth == 2] = 20.0  # long, but a real third speaker would speak more than once
    labels = engine.cluster(v, seconds)
    assert len(set(labels.tolist())) == 2


def test_a_given_number_of_speakers_is_kept():
    v, seconds, _ = _voices([10, 10, 10])
    assert len(set(engine.cluster(v, seconds, num_speakers=4).tolist())) == 4
    assert len(set(engine.cluster(v, seconds, num_speakers=2).tolist())) == 2


def test_the_speaker_with_the_most_speech_is_group_0():
    v, seconds, truth = _voices([20, 5], seed=3)
    seconds[truth == 0] = 5.0
    seconds[truth == 1] = 1.0
    labels = engine.cluster(v, seconds)
    assert (labels[truth == 0] == 0).all()


def test_correcting_needs_editor_and_a_line_structure(client, new_client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    outsider = new_client()
    assert outsider.get(f"/p/{pid}/t/{tid}/correct").status_code == 404
    assert outsider.post(f"/p/{pid}/t/{tid}/lines/0", data={"text": "x"}).status_code == 404
    # a pasted transcript without line structure can't be corrected line by line
    plain = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "raw", "body": "hello", "parse": False}).json()
    r = client.get(f"/p/{pid}/t/{plain['id']}/correct", follow_redirects=False)
    assert r.status_code == 303
    assert "/correct" not in client.get(f"/p/{pid}/t/{plain['id']}").text
    # a .vtt import can be corrected too
    vtt = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Kim>Hi there</v>\n\n00:00:03.000 --> 00:00:04.000\n<v Lee>Hello</v>\n"
    up = client.post(f"/api/v1/projects/{pid}/transcripts/upload", files={"file": ("a.vtt", vtt)}).json()
    assert "Correct</a>" in client.get(f"/p/{pid}/t/{up['id']}").text
    client.post(f"/p/{pid}/t/{up['id']}/lines/0", data={"text": "Hi there, Lee", "speaker": "Kim"})
    assert _body(client, pid, up["id"])["body"].startswith("Kim: Hi there, Lee\n")


def test_correcting_is_recorded_in_the_access_log(client, monkeypatch):
    monkeypatch.setattr(engine, "decode_audio", lambda path, max_seconds=None: [0.0])
    pid, tid = _transcribed(client)
    from app.models import TranscriptView
    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(TranscriptView).where(TranscriptView.transcript_id == tid))
    client.get(f"/p/{pid}/t/{tid}/correct")
    with SessionLocal() as db:
        after = db.scalar(select(func.count()).select_from(TranscriptView).where(TranscriptView.transcript_id == tid))
    assert after == before + 1


def test_whisper_repetition_loops_are_removed():
    from app.transcription.engine import drop_repeats

    looped = ("Did anyone in your company push back? Did anyone in your company push back? "
              "Did anyone in your")
    assert drop_repeats(looped) == ("Did anyone in your company push back?", True)
    restarted = ("Did anyone push back on storing audio with a vendor? Did anyone push back on your company? "
                 "Did anyone push back on your company? Did anyone")
    assert drop_repeats(restarted) == ("Did anyone push back on storing audio with a vendor?", True)
    # people repeat short phrases; those stay
    for said in ("No, no, no, that's fine.", "I think, I think we should go.", "Thanks for making time today."):
        assert drop_repeats(said) == (said, False)


# --- the recording form's scripts (run in Node when it is installed) -------------------------------

_NODE = __import__("shutil").which("node")
_STATIC = __import__("pathlib").Path(__file__).parent.parent / "app" / "static"


def _node(tmp_path, harness: str, script: str) -> list:
    if not _NODE:
        pytest.skip("node is not installed")
    import json
    import subprocess

    f = tmp_path / "harness.js"
    f.write_text(harness)
    out = subprocess.run([_NODE, str(f), str(_STATIC / script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return [json.loads(line) for line in out.stdout.splitlines()]


_FAKE_DOM = """
const fs = require("fs");
function el(attrs) { return { attrs, textContent: "", classList: { set: new Set(attrs.class ? attrs.class.split(" ") : []),
  toggle(c, on) { on ? this.set.add(c) : this.set.delete(c); }, add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); },
  contains(c) { return this.set.has(c); } }, getAttribute(k) { return this.attrs[k]; }, removeAttribute(k) { delete this.attrs[k]; },
  listeners: {}, addEventListener(t, f) { this.listeners[t] = f; }, contains() { return false; } }; }
"""


def test_dropped_recordings_of_any_audio_type_are_taken_and_size_is_checked(tmp_path):
    """The picker takes audio/* and video/*, so a dropped .aiff must not be "of another type"; a file over the
    server's limit is named before the form is sent."""
    harness = _FAKE_DOM + """
const input = el({}); input.multiple = false; input.files = []; input.msg = ""; input.setCustomValidity = m => input.msg = m;
const picked = el({});
const box = el({"data-accept": ".mp3,.m4a,audio/*,video/*", "data-max-bytes": String(500 * 1000000)});
box.querySelector = s => s === ".drop-input" ? input : picked; box.nextElementSibling = null;
global.document = { querySelectorAll: () => [box] };
global.DataTransfer = function () { const files = []; this.items = { add: f => files.push(f) }; this.files = files; };
eval(fs.readFileSync(process.argv[2], "utf8"));
for (const f of [{name: "memo.aiff", type: "audio/aiff", size: 10}, {name: "talk.mts", type: "video/mp2t", size: 10},
                 {name: "notes.pdf", type: "application/pdf", size: 10}, {name: "call.mp3", type: "", size: 900 * 1000000}]) {
  box.listeners.drop({ preventDefault() {}, dataTransfer: { items: [], files: [f] } });
  console.log(JSON.stringify([input.files.map(x => x.name), picked.textContent, input.msg, box.classList.contains("too-big")]));
}
"""
    aiff, mts, pdf, big = _node(tmp_path, harness, "drop.js")
    assert aiff == [["memo.aiff"], "memo.aiff", "", False]
    assert mts[0] == ["talk.mts"]
    assert pdf[0] == [] and "Left out 1 file of another type" in pdf[1]
    assert big == [["call.mp3"], "call.mp3 is 900 MB, and the most this server accepts is 500 MB.",
                   "call.mp3 is 900 MB, and the most this server accepts is 500 MB.", True]


def test_recordings_page_reloads_only_when_a_recording_finishes(tmp_path):
    """A failed recording waiting to be dismissed reloaded the page on every poll while another one ran,
    which also threw away anything typed into the forms below."""
    harness = _FAKE_DOM + """
function row(id, status) {
  const li = el({"data-job": id, class: "job job-" + status});
  const state = el({}), bar = el({value: "0"}), title = el({}); title.textContent = id;
  li.querySelector = s => s === ".job-state" ? state : s === "progress" ? bar : title;
  Object.defineProperty(li, "className", { set(v) { li.classList.set = new Set(v.split(" ")); } });
  li.state = state; li.bar = bar; return li;
}
const failed = row("f", "failed"), running = row("r", "running");
const list = el({"data-poll": "/x"});
list.querySelector = () => running.classList.contains("job-running") ? running : null;
list.querySelectorAll = () => [failed, running];
let reloads = 0, timers = [];
global.location = { reload() { reloads++; } };
global.setTimeout = f => timers.push(f);
global.document = { hidden: false, getElementById: id => id === "recordings" ? list : null, addEventListener() {} };
let answer;
global.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve(answer) });
eval(fs.readFileSync(process.argv[2], "utf8"));
async function poll(jobs) { answer = { jobs }; const t = timers.shift(); t(); await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r)); }
(async () => {
  await poll([{id: "f", status: "failed"}, {id: "r", status: "running", stage: "words", stage_text: "Writing down the words", progress: 0.5}]);
  console.log(JSON.stringify([reloads, running.state.textContent, running.bar.attrs.value]));
  await poll([{id: "f", status: "failed"}, {id: "r", status: "running", stage: "download", stage_text: "Downloading the speech model (only the first time)", progress: 0}]);
  console.log(JSON.stringify([reloads, running.state.textContent, "value" in running.bar.attrs]));
  await poll([{id: "f", status: "failed"}]);
  console.log(JSON.stringify([reloads]));
})();
"""
    words, download, done = _node(tmp_path, harness, "recordings.js")
    assert words[0] == 0 and words[1] == "Writing down the words · 50%"
    assert download == [0, "Downloading the speech model (only the first time)", False]  # no made-up percent
    assert done == [1]  # the running one finished: reload to show its transcript


def test_saving_one_line_keeps_edits_typed_in_other_lines(tmp_path):
    """Each line on the Correct page is its own form, and saving one reloaded the page, which threw away
    what was typed in the other lines. correct.js saves the line in place."""
    harness = """
const fs = require("fs");
function node(id, extra) {
  const n = Object.assign({ id, classes: new Set(), removed: false, replacedBy: null, listeners: {},
    classList: null, closest(s) { return this.li || null; }, addEventListener(t, f) { this.listeners[t] = f; },
    replaceWith(o) { this.replacedBy = o; }, remove() { this.removed = true; }, setAttribute() {},
    querySelector() { return null; }, querySelectorAll() { return []; } }, extra || {});
  n.classList = { toggle: (c, on) => on ? n.classes.add(c) : n.classes.delete(c) };
  return n;
}
function line(id, text, speaker) {
  const li = node(id);
  const ta = { value: text, defaultValue: text }, sp = { value: speaker, defaultValue: speaker };
  const button = { disabled: false };
  const form = node(id + "-form", { action: "/save/" + id, li, submitted: false, submit() { this.submitted = true; } });
  form.querySelectorAll = () => [ta, sp];
  form.querySelector = s => s === "button" ? button : null;
  ta.form = form; sp.form = form;
  li.querySelector = () => form;
  li.form = form; li.ta = ta; li.sp = sp; li.button = button;
  return li;
}
const a = line("line-0", "helo there", "Speaker 1"), b = line("line-1", "second line", "Speaker 2");
const list = node("list"); list.querySelector = s => [a, b].find(x => x.classes.has("unsaved")) || null;
let flash = null;
global.window = { fetch: 1, DOMParser: 1, addEventListener(t, f) { this[t] = f; } };
global.document = { querySelector: s => s === "section.correct ol.lines" ? list : s === "main > p.flash" ? flash : null,
  importNode: n => n };
global.FormData = function (f) { this.f = f; };
let reply;
global.fetch = () => reply;
global.DOMParser = function () { this.parseFromString = h => h; };
eval(fs.readFileSync(process.argv[2], "utf8"));
const tick = () => new Promise(r => setImmediate(r));
function page(rows, msg) {
  return { querySelector: s => s === "section.correct" ? {} : s === "main > p.flash" ? (msg ? { msg } : null) : null,
           getElementById: id => rows[id] || null };
}
function freshRow(text, speaker) { const r = line("x", text, speaker); return r; }
(async () => {
  // type in both lines, save only the first
  a.ta.value = "hello there"; list.listeners.input({ target: a.ta });
  b.ta.value = "second line, fixed"; list.listeners.input({ target: b.ta });
  const leaveBefore = { returnValue: null, preventDefault() { this.prevented = true; } };
  window.beforeunload(leaveBefore);
  reply = Promise.resolve({ ok: true, text: () => Promise.resolve(page({ "line-0": freshRow("hello there", "Speaker 1") })) });
  list.listeners.submit({ target: a.form, preventDefault() {} });
  await tick(); await tick(); await tick();
  console.log(JSON.stringify([!!leaveBefore.prevented, !!a.replacedBy, b.ta.value, b.classes.has("unsaved"), a.form.submitted]));
  // a save the server refuses: the page comes back with the old words and a notice
  b.button.disabled = false;
  reply = Promise.resolve({ ok: true, text: () => Promise.resolve(page({ "line-1": freshRow("second line", "Speaker 2") }, "Write some words.")) });
  list.listeners.submit({ target: b.form, preventDefault() {} });
  await tick(); await tick(); await tick();
  console.log(JSON.stringify([!!b.replacedBy, b.ta.value, b.button.disabled]));
  // no network: fall back to an ordinary form post
  reply = Promise.reject(new Error("offline"));
  list.listeners.submit({ target: b.form, preventDefault() {} });
  await tick(); await tick(); await tick();
  console.log(JSON.stringify([b.form.submitted]));
})();
"""
    saved, refused, offline = _node(tmp_path, harness, "correct.js")
    assert saved == [True, True, "second line, fixed", True, False]
    assert refused == [False, "second line, fixed", False]
    assert offline == [True]



def test_workspaces_take_turns_in_the_queue(client, tx_on):
    """One workspace uploading several recordings doesn't make another wait for all of them."""
    _, busy = make_project(client, "Busy")
    _, other = make_project(client, "Other")
    busy_jobs = []
    for i in range(3):
        _upload(client, busy["id"], name=f"busy {i}.m4a")
        busy_jobs.append(client.get(f"/p/{busy['id']}/recordings.json").json()["jobs"][-1]["id"])
    _upload(client, other["id"], name="other.m4a")
    other_job = client.get(f"/p/{other['id']}/recordings.json").json()["jobs"][0]["id"]

    order = []
    worker = _worker(FakeTranscriber())
    while worker.run_once():
        with SessionLocal() as db:
            done = db.scalars(select(TranscriptionJob.id).where(TranscriptionJob.status == "done")
                              .order_by(TranscriptionJob.started_at)).all()
        order = [str(j) for j in done]
    assert order == [busy_jobs[0], other_job, busy_jobs[1], busy_jobs[2]]

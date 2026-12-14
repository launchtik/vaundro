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
from app.transcription import engine, jobs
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
    _worker(FakeTranscriber(error=RuntimeError("onnxruntime: secret internal detail"))).run_once()
    err = client.get(f"/p/{pid}/recordings.json").json()["jobs"][0]["error"]
    assert "secret" not in err and "server log" in err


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
    assert _job(job_id).status == "queued"
    with SessionLocal() as db:
        db.execute(text("UPDATE transcription_jobs SET status='running', attempts=2, "
                        "heartbeat_at = now() - interval '1 hour' WHERE id = :j"), {"j": job_id})
        db.commit()
        w._requeue_stale(db)
    job = _job(job_id)
    assert job.status == "failed" and "stopped twice" in job.error and _audio_pieces(job_id) == 0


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
    assert "same name" in client.get(f"/p/{pid}/t/{tid}/correct").text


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

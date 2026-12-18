"""The transcription queue: uploads become jobs, a worker turns jobs into transcripts.

Everything goes through Postgres, so the worker can be the web app itself (TRANSCRIBE=app) or a
separate container that shares only the database (TRANSCRIBE=worker). The recording is stored in
`transcription_audio` while its job waits and deleted as soon as the job is done or has failed, or someone
removes it. On hosted plans a job can also be "held": the recording didn't fit in the transcription hours
left, or the workspace was read-only because of its plan. A held job keeps its recording and goes back in the
queue by itself once it fits (``release_held``).

This module imports no speech libraries; the worker loads app.transcription.engine when it starts.
"""
from __future__ import annotations

import logging
import os
import socket
import tempfile
import threading
import time
import uuid
from datetime import date, timedelta

from fastapi import HTTPException, UploadFile
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app import services
from app.config import get_settings
from app.billing import usage
from app.models import Project, Transcript, TranscriptionJob, User, Workspace
from app.transcription import models as mdl

log = logging.getLogger(__name__)

PIECE_BYTES = 4 * 1024 * 1024
# File types offered in the picker. Anything ffmpeg reads works; the list only guides the picker.
AUDIO_EXTENSIONS = (".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma", ".amr", ".webm",
                    ".mp4", ".m4v", ".mov", ".mkv", ".avi", ".3gp")
ACCEPT = ",".join(AUDIO_EXTENSIONS) + ",audio/*,video/*"
STALE_AFTER_S = 10 * 60      # a running job with no heartbeat for this long is handed to another worker
WORKER_SEEN_S = 120          # a worker that checked in this recently counts as running
MAX_ATTEMPTS = 2
UPLOAD_ABANDONED_S = 60 * 60  # an upload still being stored after this long was cut off (the server restarted)
MODEL_UNAVAILABLE = ("The speech model on this server couldn't be downloaded or checked, so this recording wasn't "
                     "transcribed. Whoever runs this server can find the reason in its log.")
ACTIVE = ("uploading", "queued", "running")
HELD = "held"
RELEASE_EVERY_S = 5 * 60     # how often a worker checks whether held recordings fit now

STAGES = {  # stage key -> (words shown, share of the progress bar before it, share it takes)
    "download": ("Downloading the speech model (only the first time)", 0.0, 0.0),
    "load": ("Getting the speech model ready", 0.0, 0.02),
    "speech": ("Finding speech", 0.02, 0.03),
    "speakers": ("Telling speakers apart", 0.05, 0.25),
    "words": ("Writing down the words", 0.30, 0.68),
    "save": ("Saving the transcript", 0.98, 0.02),
}


# --- settings -----------------------------------------------------------------------------

def mode() -> str:
    m = (get_settings().transcribe or "off").strip().lower()
    return m if m in ("worker", "app") else "off"


def enabled() -> bool:
    return mode() != "off"


def model_name() -> str:
    return get_settings().transcribe_model


def model_dir() -> str:
    return os.path.expanduser(get_settings().transcribe_model_dir)


HOSTED_MAX_UPLOAD_MB = 100  # Cloudflare, in front of app.vaundro.com, refuses a request over 100 MiB
DEFAULT_MAX_UPLOAD_MB = 500


def max_upload_mb() -> int:
    """TRANSCRIBE_MAX_UPLOAD_MB, or the default for this kind of server when it isn't set."""
    s = get_settings()
    if s.transcribe_max_upload_mb is not None:
        return s.transcribe_max_upload_mb
    return HOSTED_MAX_UPLOAD_MB if s.hosted else DEFAULT_MAX_UPLOAD_MB


def max_upload_bytes() -> int:
    return max_upload_mb() * 1_000_000


def too_big_message() -> str:
    """Why a recording was refused, and what to do instead."""
    return (f"This file is larger than {max_upload_mb()} MB, the most this server accepts. "
            "Upload just the audio instead (for example an .m4a or .mp3 saved from the recording), "
            "which is usually much smaller")


def worker_running(db: Session) -> bool:
    if mode() == "app":
        return _thread is not None and _thread.is_alive()
    return bool(db.scalar(text("SELECT 1 FROM transcription_workers WHERE seen_at > now() - make_interval(secs => :s) "
                               "LIMIT 1"), {"s": WORKER_SEEN_S}))


def info() -> dict:
    """What the upload form says about this server's transcription."""
    spec = mdl.MODELS.get(model_name())
    return {"enabled": enabled(), "model": model_name(), "label": spec.label if spec else model_name(),
            "languages": spec.languages if spec else "", "language_choice": bool(spec and spec.kind == "whisper"),
            "max_minutes": get_settings().transcribe_max_minutes, "max_mb": max_upload_mb(),
            "accept": ACCEPT, "speakers": get_settings().transcribe_speakers,
            "max_bytes": max_upload_bytes(), "stages": {k: v[0] for k, v in STAGES.items()}}


# --- jobs ---------------------------------------------------------------------------------

async def create_job(db: Session, project: Project, user: User, file: UploadFile, *, title: str = "",
                     participant: str = "", interview_date: date | None = None, num_speakers: int | None = None,
                     language: str = "") -> TranscriptionJob:
    """Store an uploaded recording, in pieces, and queue it. Reads the upload a piece at a time."""
    if not enabled():
        raise HTTPException(403, "transcribing recordings is off on this server")
    name = (file.filename or "recording").rsplit("/", 1)[-1].rsplit("\\", 1)[-1][:200]
    if num_speakers is not None and not 1 <= num_speakers <= 10:
        raise HTTPException(422, "number of speakers must be 1 to 10")
    language = (language or "").strip().lower()[:8]
    if language and language not in LANGUAGES:
        raise HTTPException(422, "unknown language")
    ws = db.get(Workspace, project.workspace_id)
    problem = usage.upload_problem(db, ws) if ws is not None else None
    if problem:
        raise HTTPException(402, problem)
    job = TranscriptionJob(project_id=project.id, created_by=user.id, filename=name, model=model_name(),
                           title=(title.strip() or services.title_from_filename(name))[:300],
                           participant=participant.strip()[:200] or None, interview_date=interview_date,
                           num_speakers=num_speakers, language=language or None, status="uploading")
    db.add(job)
    db.commit()
    limit, size, seq = max_upload_bytes(), 0, 0
    try:
        while True:
            piece = await file.read(PIECE_BYTES)
            if not piece:
                break
            size += len(piece)
            if size > limit:
                raise HTTPException(413, f"{name}: {too_big_message()}.")
            db.execute(text("INSERT INTO transcription_audio (job_id, seq, data) VALUES (:j, :s, :d)"),
                       {"j": job.id, "s": seq, "d": piece})
            db.commit()
            seq += 1
        if size == 0:
            raise HTTPException(422, f"{name}: the file is empty")
    except BaseException:
        db.rollback()
        db.execute(delete(TranscriptionJob).where(TranscriptionJob.id == job.id))
        db.commit()
        raise
    job.size_bytes, job.status = size, "queued"
    db.commit()
    return job


def jobs_for(db: Session, project_id: uuid.UUID) -> list[TranscriptionJob]:
    """Jobs to show on the project page: waiting, running, and failed ones not yet dismissed."""
    return list(db.scalars(select(TranscriptionJob).where(TranscriptionJob.project_id == project_id,
                                                          TranscriptionJob.status.in_(ACTIVE + (HELD, "failed")))
                           .order_by(TranscriptionJob.created_at)))


def get_job(db: Session, project: Project, job_id: uuid.UUID) -> TranscriptionJob:
    job = db.get(TranscriptionJob, job_id)
    if job is None or job.project_id != project.id:
        raise HTTPException(404, "transcription not found")
    return job


def cancel(db: Session, job: TranscriptionJob) -> None:
    """Remove a job and its recording. A running job notices at its next progress update and stops."""
    db.execute(delete(TranscriptionJob).where(TranscriptionJob.id == job.id))
    db.commit()


def as_dict(job: TranscriptionJob) -> dict:
    words, _, _ = STAGES.get(job.stage or "", (None, 0, 0))
    return {"id": str(job.id), "title": job.title, "filename": job.filename, "status": job.status,
            "stage": job.stage, "stage_text": words, "progress": round(job.progress or 0, 3), "error": job.error,
            "model": job.model, "transcript_id": str(job.transcript_id) if job.transcript_id else None,
            "duration_s": job.duration_s, "created_at": job.created_at.isoformat() if job.created_at else None}


# Languages offered for Whisper (it detects the language when none is chosen). Codes are Whisper's.
LANGUAGES = {"en": "English", "ko": "Korean", "ja": "Japanese", "zh": "Chinese", "es": "Spanish", "fr": "French",
             "de": "German", "pt": "Portuguese", "it": "Italian", "nl": "Dutch", "sv": "Swedish", "pl": "Polish",
             "tr": "Turkish", "ru": "Russian", "uk": "Ukrainian", "ar": "Arabic", "hi": "Hindi", "id": "Indonesian",
             "vi": "Vietnamese", "th": "Thai"}


# --- the worker ---------------------------------------------------------------------------

class Cancelled(Exception):
    pass


class Held(Exception):
    pass


def release_held(db: Session) -> int:
    """Put held recordings back in the queue once they fit: the workspace can be changed again and the hours
    left cover the recording's length. Returns how many went back. The caller commits."""
    released = 0
    for job in db.scalars(select(TranscriptionJob).where(TranscriptionJob.status == HELD)
                          .order_by(TranscriptionJob.created_at).with_for_update(skip_locked=True)):
        project = db.get(Project, job.project_id)
        ws = db.get(Workspace, project.workspace_id) if project is not None else None
        if ws is None or usage.hold_reason(db, ws, job.duration_s or 0) is None:
            job.status, job.error, job.stage, job.progress = "queued", None, None, 0
            released += 1
    return released


class Worker:
    """Takes queued jobs one at a time. Keeps loaded models between jobs, and frees them after
    TRANSCRIBE_IDLE_UNLOAD_MINUTES without work (a loaded model holds 1 to 2.5 GB; reloading it
    takes a few seconds when its files are in the disk cache, up to about a minute when they aren't)."""

    def __init__(self, session_factory=None, *, transcriber_factory=None, worker_id: str | None = None,
                 clock=time.monotonic):
        from app.db import SessionLocal
        self.session_factory = session_factory or SessionLocal
        if transcriber_factory is None:
            check_installed()
        self.transcriber_factory = transcriber_factory or _real_transcriber
        self.id = worker_id or f"{socket.gethostname()}-{os.getpid()}"
        self._transcribers: dict[tuple[str, str], object] = {}
        self._clock = clock
        self._last_work = clock()
        self._last_release = None

    # one pass of the loop; returns True when it did a job
    def run_once(self) -> bool:
        with self.session_factory() as db:
            self._check_in(db)
            self._requeue_stale(db)
            now = self._clock()
            if self._last_release is None or now - self._last_release >= RELEASE_EVERY_S:
                self._last_release = now
                if release_held(db):
                    db.commit()
            job_id = self._claim(db)
        if job_id is None:
            self.unload_if_idle()
            return False
        try:
            self._process(job_id)
        finally:
            self._last_work = self._clock()
        return True

    def unload_if_idle(self) -> bool:
        """Free the loaded models once the worker has had no work for the configured time."""
        minutes = get_settings().transcribe_idle_unload_minutes
        if not self._transcribers or minutes <= 0 or self._clock() - self._last_work < minutes * 60:
            return False
        self.unload()
        return True

    def unload(self) -> None:
        self._transcribers.clear()
        _release_memory()
        log.info("transcription worker %s freed its models after %s idle minutes",
                 self.id, get_settings().transcribe_idle_unload_minutes)

    def run_forever(self, stop: threading.Event, poll_s: float = 3.0) -> None:
        log.info("transcription worker %s started (model %s)", self.id, model_name())
        while not stop.is_set():
            try:
                if not self.run_once():
                    stop.wait(poll_s)
            except Exception:  # keep the worker alive; the job itself is marked failed in _process
                log.exception("transcription worker loop error")
                stop.wait(poll_s * 5)

    def _check_in(self, db: Session) -> None:
        db.execute(text("INSERT INTO transcription_workers (id, models, seen_at) VALUES (:i, :m, now()) "
                        "ON CONFLICT (id) DO UPDATE SET models = EXCLUDED.models, seen_at = now()"),
                   {"i": self.id, "m": [model_name()]})
        db.execute(text("DELETE FROM transcription_workers WHERE seen_at < now() - interval '1 day'"))
        db.commit()

    def _requeue_stale(self, db: Session) -> None:
        stale = db.scalars(select(TranscriptionJob).where(
            TranscriptionJob.status == "running",
            TranscriptionJob.heartbeat_at < func.now() - timedelta(seconds=STALE_AFTER_S))
            .with_for_update(skip_locked=True)).all()
        for job in stale:
            if job.attempts >= MAX_ATTEMPTS:
                self._fail(db, job, "The transcription stopped twice before finishing (the server may have run "
                                    "out of memory). Try a shorter recording, or ask whoever runs this server.",
                           server_fault=True)
            else:
                job.status, job.stage, job.progress, job.retried_at = "queued", None, 0, _now(db)
                log.warning("transcription %s stopped without finishing; queued again", job.id)
        # The form is read whole before a job exists, so "uploading" only lasts while it is copied into the
        # database. One left in that state was cut off by a restart: without this it showed as uploading forever.
        for job in db.scalars(select(TranscriptionJob).where(
                TranscriptionJob.status == "uploading",
                TranscriptionJob.created_at < func.now() - timedelta(seconds=UPLOAD_ABANDONED_S))
                .with_for_update(skip_locked=True)):
            self._fail(db, job, "The upload didn't finish. Upload the recording again.")
        db.commit()

    def _claim(self, db: Session) -> uuid.UUID | None:
        # Fair between workspaces: the next recording comes from the workspace with the fewest being
        # transcribed now, then the one whose turn was longest ago (or never), then the oldest upload. So
        # one workspace uploading twenty recordings doesn't make everyone else wait for all twenty; the
        # workspaces take turns. Within a workspace, recordings go in the order they were uploaded.
        row = db.execute(text("""
            WITH turns AS (
                SELECT p.workspace_id,
                       count(*) FILTER (WHERE j.status = 'running') AS running,
                       max(j.started_at) AS last_turn
                FROM transcription_jobs j JOIN projects p ON p.id = j.project_id
                WHERE j.status IN ('queued', 'running') OR j.started_at > now() - interval '1 day'
                GROUP BY p.workspace_id)
            UPDATE transcription_jobs SET status = 'running', started_at = clock_timestamp(),
                   heartbeat_at = now(), attempts = attempts + 1, stage = 'load', progress = 0
            WHERE id = (SELECT j.id FROM transcription_jobs j
                        JOIN projects p ON p.id = j.project_id
                        LEFT JOIN turns t ON t.workspace_id = p.workspace_id
                        WHERE j.status = 'queued'
                        ORDER BY coalesce(t.running, 0), t.last_turn NULLS FIRST, j.created_at
                        FOR UPDATE OF j SKIP LOCKED LIMIT 1)
            RETURNING id""")).first()
        db.commit()
        return row[0] if row else None

    def _fail(self, db: Session, job: TranscriptionJob, message: str, *, server_fault: bool = False) -> None:
        job.status, job.error, job.finished_at, job.server_fault = "failed", message, _now(db), server_fault
        db.execute(text("DELETE FROM transcription_audio WHERE job_id = :j"), {"j": job.id})

    def _transcriber(self, model: str, language: str):
        key = (model, language)
        if key not in self._transcribers:
            if len(self._transcribers) >= 2:  # keep memory bounded: at most two loaded setups
                self._transcribers.pop(next(iter(self._transcribers)))
            self._transcribers[key] = self.transcriber_factory(model, language)
        return self._transcribers[key]

    def _process(self, job_id: uuid.UUID) -> None:
        from app.transcription import engine
        from app.transcription.build import to_parsed

        s = get_settings()
        stop_beat = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job_id, stop_beat), daemon=True)
        beat.start()
        path = None
        try:
            with self.session_factory() as db:
                job = db.get(TranscriptionJob, job_id)
                if job is None:
                    return
                model, language, speakers = job.model, job.language or "", job.num_speakers
                path = self._write_recording(db, job_id, job.filename)
            reporter = _Reporter(self.session_factory, job_id)
            reporter("load", 0)
            audio = engine.decode_audio(path, max_seconds=s.transcribe_max_minutes * 60)
            os.unlink(path)
            path = None
            with self.session_factory() as db:  # hosted plans: does it fit in the hours left, may it be added?
                job = db.get(TranscriptionJob, job_id, with_for_update=True)
                project = db.get(Project, job.project_id) if job is not None else None
                ws = db.get(Workspace, project.workspace_id) if project is not None else None
                seconds = len(audio) / engine.SAMPLE_RATE
                reason = usage.hold_reason(db, ws, seconds) if ws is not None else None
                if reason:
                    # Keep the recording and wait; release_held queues it again once it fits.
                    job.status, job.error, job.stage, job.progress = HELD, reason, None, 0
                    job.duration_s = seconds
                    job.attempts -= 1  # waiting isn't a try: else one restart after release counts as the second
                    db.commit()
                    raise Held()
                db.commit()
            if model not in mdl.MODELS:
                model = model_name()
            if (model, language) not in self._transcribers and self.transcriber_factory is _real_transcriber:
                self._download_models(model, reporter)
            tr = self._transcriber(model, language)
            result = tr.transcribe(audio, on_progress=reporter, num_speakers=speakers)
            del audio
            reporter("save", 0)
            if not any(p.text.strip() for p in result.parts):
                raise engine.TranscriptionError("No speech was found in this recording.")
            parsed = to_parsed(result.parts)
            with self.session_factory() as db:
                job = db.get(TranscriptionJob, job_id, with_for_update=True)
                if job is None:
                    raise Cancelled()
                project = db.get(Project, job.project_id)
                t = Transcript(project_id=project.id, title=job.title, body=parsed.body, segments=parsed.segments,
                               participant=job.participant, interview_date=job.interview_date, source="audio",
                               source_ref=job.filename)
                db.add(t)
                db.flush()
                job.status, job.stage, job.progress, job.transcript_id = "done", None, 1.0, t.id
                job.duration_s, job.finished_at = result.duration_s, _now(db)
                ws = db.get(Workspace, project.workspace_id)
                if ws is not None:
                    usage.record(db, ws, job.id, result.duration_s)
                db.execute(text("DELETE FROM transcription_audio WHERE job_id = :j"), {"j": job_id})
                db.commit()
            log.info("transcribed %s: %.0f s of audio", job_id, result.duration_s)
        except Cancelled:
            log.info("transcription %s was cancelled", job_id)
        except Held:
            log.info("transcription %s is held until the workspace's plan has room for it", job_id)
        except Exception as e:
            server_fault = not isinstance(e, engine.TranscriptionError)  # a TranscriptionError is about the file
            if isinstance(e, engine.TranscriptionError):
                message = str(e)
            elif isinstance(e, mdl.ModelUnavailable):
                log.error("transcription %s: %s", job_id, e)
                message = MODEL_UNAVAILABLE
            else:
                log.exception("transcription %s failed", job_id)
                message = "Something went wrong while transcribing this recording. The details are in the server log."
            with self.session_factory() as db:
                job = db.get(TranscriptionJob, job_id, with_for_update=True)
                if job is None or job.status != "running":
                    pass  # cancelled or already handed on meanwhile
                elif server_fault and job.attempts < MAX_ATTEMPTS:
                    # The server's fault, and maybe passing (memory, a download, the database): one more try.
                    # The recording is still in transcription_audio, so nothing has to be uploaded again.
                    job.status, job.stage, job.progress, job.error = "queued", None, 0, None
                    job.retried_at = _now(db)
                    log.warning("transcription %s failed on try %d; queued again", job_id, job.attempts)
                else:
                    self._fail(db, job, message, server_fault=server_fault)
                db.commit()
        finally:
            stop_beat.set()
            if path and os.path.exists(path):
                os.unlink(path)

    def _download_models(self, model: str, reporter: "_Reporter") -> None:
        """Fetch any model file that isn't on disk yet (a new server's first recording), showing how far it got.
        The first download is about half a gigabyte to a gigabyte and can take minutes."""
        names = mdl.needed(model, get_settings().transcribe_speakers)
        total = mdl.missing_mb(names, model_dir())
        if not total:
            return
        done = 0
        for name in names:
            if mdl.is_downloaded(name, model_dir()):
                continue
            size = mdl.MODELS[name].size_mb
            mdl.ensure_model(name, model_dir(),
                             on_progress=lambda f, d=done, n=size: reporter("download", (d + f * n) / total))
            done += size

    def _write_recording(self, db: Session, job_id: uuid.UUID, filename: str) -> str:
        suffix = os.path.splitext(filename)[1][:10]
        fd, path = tempfile.mkstemp(prefix="vaundro-rec-", suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            seqs = db.scalars(text("SELECT seq FROM transcription_audio WHERE job_id = :j ORDER BY seq"),
                              {"j": job_id}).all()
            for seq in seqs:  # one piece in memory at a time
                f.write(db.scalar(text("SELECT data FROM transcription_audio WHERE job_id = :j AND seq = :s"),
                                  {"j": job_id, "s": seq}))
        return path

    def _heartbeat(self, job_id: uuid.UUID, stop: threading.Event) -> None:
        while not stop.wait(30):
            try:
                with self.session_factory() as db:
                    db.execute(update(TranscriptionJob).where(TranscriptionJob.id == job_id,
                                                              TranscriptionJob.status == "running")
                               .values(heartbeat_at=func.now()))
                    db.commit()
            except Exception:
                log.warning("transcription heartbeat failed", exc_info=True)


class _Reporter:
    """Progress callback for the engine: writes the stage and overall progress, at most every 2 s.
    Raises Cancelled when the job has been removed meanwhile."""

    def __init__(self, session_factory, job_id):
        self.session_factory, self.job_id = session_factory, job_id
        self.last, self.last_stage = 0.0, None

    def __call__(self, stage: str, fraction: float) -> None:
        now = time.monotonic()
        if stage == self.last_stage and now - self.last < 2 and fraction < 1:
            return
        self.last, self.last_stage = now, stage
        _, base, share = STAGES.get(stage, (None, 0, 0))
        with self.session_factory() as db:
            n = db.execute(update(TranscriptionJob).where(TranscriptionJob.id == self.job_id)
                           .values(stage=stage, progress=min(base + share * max(0.0, min(fraction, 1.0)), 0.99),
                                   heartbeat_at=func.now())).rowcount
            db.commit()
        if not n:
            raise Cancelled()


def _release_memory() -> None:
    """Hand freed memory back to the operating system. The models are native (onnxruntime) memory,
    which glibc keeps for reuse after it is freed unless asked to return it."""
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):  # not glibc (musl, macOS): the memory is reused, not returned
        pass


def _now(db: Session):
    return db.scalar(text("SELECT now()"))


def check_installed() -> None:
    """Raise a clear error when the speech libraries (the "transcribe" extra) aren't installed."""
    try:
        import av  # noqa: F401
        import numpy  # noqa: F401
        import sherpa_onnx  # noqa: F401
    except ImportError as e:
        raise RuntimeError('Transcription needs the "transcribe" extra: pip install "vaundro[transcribe]", '
                           "or build the Docker image with --build-arg EXTRAS=transcribe") from e


def _real_transcriber(model: str, language: str):
    from app.transcription.engine import Transcriber
    s = get_settings()
    return Transcriber(model, model_dir(), threads=s.transcribe_threads, diarize=s.transcribe_speakers,
                       language=language)


# --- TRANSCRIBE=app: a worker thread inside the web app -------------------------------------

_thread: threading.Thread | None = None
_stop = threading.Event()


def start_background() -> None:
    global _thread
    if mode() != "app" or (_thread and _thread.is_alive()):
        return
    try:
        worker = Worker()
    except RuntimeError as e:
        log.error("TRANSCRIBE=app but transcription can't start: %s", e)
        return
    _stop.clear()
    _thread = threading.Thread(target=worker.run_forever, args=(_stop,), name="transcription", daemon=True)
    _thread.start()


def stop_background() -> None:
    _stop.set()

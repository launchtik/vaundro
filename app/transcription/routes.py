"""Pages and API for uploading recordings and correcting transcripts.

Web:  POST /p/{project}/recordings                 upload a recording (editor)
      GET  /p/{project}/recordings.json            progress of this project's recordings (viewer)
      POST /p/{project}/recordings/{job}/remove    cancel, or dismiss a failed one (editor)
      GET  /p/{project}/t/{transcript}/correct     correct a transcript line by line (editor)
      POST /p/{project}/t/{transcript}/lines/{i}   save one line (editor)
      POST /p/{project}/t/{transcript}/speakers    rename a speaker everywhere (editor)
API:  /api/v1/projects/{project}/recordings[/{job}]  the same queue, as JSON
"""
from __future__ import annotations

import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app import access_log, auth, billing, flash
from app.config import get_settings
from app.api.deps import SessionDep, get_project
from app.models import Project, User, Workspace
from app.transcription import correct, jobs
from app.transcription.build import FLAG_TEXT
from app.web import WebUser, _project, _redirect, _render, _transcript

router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/projects/{project_id}/recordings", tags=["recordings"])


def _int_or_none(v: str) -> int | None:
    try:
        return int(v) if v.strip() else None
    except ValueError:
        raise HTTPException(422, "number of speakers must be a number")


def _date_or_none(v: str) -> date | None:
    try:
        return date.fromisoformat(v) if v.strip() else None
    except ValueError:
        return None


# --- the size limit, before the upload is read ----------------------------------------------

_UPLOAD_PATH = re.compile(r"^/(?:p|api/v1/projects)/([0-9a-fA-F-]{36})/recordings/?$")
FORM_SLACK_BYTES = 1024 * 1024  # the form's other fields and multipart headers
_IMPORT_PATH = re.compile(r"^/(?:w/[^/]+|api/v1/workspaces/[^/]+)/import/?$")  # workspace export zips (IMPORT_MAX_MB)
OTHER_MAX_BYTES = 200 * 1024 * 1024  # any other post: room for a batch of 5 MB transcripts or a 20 MB CSV


class UploadLimit:
    """Refuse a recording larger than TRANSCRIBE_MAX_UPLOAD_MB before its body is read, and any other post
    larger than IMPORT_MAX_MB (workspace imports) or OTHER_MAX_BYTES once it has sent that much.

    The form parser writes the whole upload to a temporary file before the route runs, so without
    this a 20 GB upload filled the server's disk first and was refused only afterwards. A request
    that says its size is refused at once (the web form gets the project page with the reason); one
    that doesn't is stopped as soon as it has sent more than the limit."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        m = _UPLOAD_PATH.match(scope.get("path", ""))
        if not m:
            if _IMPORT_PATH.match(scope["path"]):
                limit = get_settings().import_max_mb * 1024 * 1024 + FORM_SLACK_BYTES
            else:
                limit = OTHER_MAX_BYTES
            return await self.app(scope, _counted(receive, limit, "This upload is too large for this server"), send)
        limit = jobs.max_upload_bytes() + FORM_SLACK_BYTES
        too_big = jobs.too_big_message()
        try:
            length = int(Headers(scope=scope).get("content-length") or -1)
        except ValueError:
            length = -1
        if length > limit:
            if scope["path"].startswith("/api/"):
                response = JSONResponse({"detail": too_big + "."}, status_code=413,
                                        headers={"Connection": "close"})
            else:
                response = RedirectResponse(f"/p/{m[1]}?{flash.query(too_big + '.')}#recordings", status_code=303,
                                            headers={"Connection": "close"})
            return await response(scope, receive, send)
        return await self.app(scope, _counted(receive, limit, too_big), send)


def _counted(receive, limit: int, too_big: str):
    """``receive`` that stops the request with 413 once more than ``limit`` bytes of body have come in."""
    seen = 0

    async def limited():
        nonlocal seen
        message = await receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(413, too_big + ".")
        return message

    return limited


# --- web: recordings ----------------------------------------------------------------------

@router.post("/p/{project_id}/recordings")
async def upload_recording(project_id: uuid.UUID, request: Request, file: UploadFile = File(...),
                           title: str = Form(""), participant: str = Form(""), interview_date: str = Form(""),
                           speakers: str = Form(""), language: str = Form(""),
                           user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    if not jobs.enabled():
        return _redirect(f"/p/{p.id}", "Transcribing recordings is off on this server.")
    if not file.filename:
        return _redirect(f"/p/{p.id}", "Choose a recording.")
    try:
        job = await jobs.create_job(db, p, user, file, title=title, participant=participant,
                                    interview_date=_date_or_none(interview_date), num_speakers=_int_or_none(speakers),
                                    language=language)
    except HTTPException as e:
        detail = str(e.detail)
        return _redirect(f"/p/{p.id}#recordings", detail[:1].upper() + detail[1:] + ("" if detail.endswith(".") else "."))
    return _redirect(f"/p/{p.id}#recordings", f"Uploaded {job.filename}. It's being transcribed on this server.")


@router.get("/p/{project_id}/recordings.json")
def recordings_json(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "viewer")
    return JSONResponse({"jobs": [jobs.as_dict(j) for j in jobs.jobs_for(db, p.id)]},
                        headers={"Cache-Control": "no-store"})


@router.post("/p/{project_id}/recordings/{job_id}/remove")
def remove_recording(project_id: uuid.UUID, job_id: uuid.UUID, request: Request, user: User = WebUser,
                     db: Session = SessionDep):
    # A failed or waiting recording can be removed while the workspace is read-only because of its plan:
    # deleting is always allowed, and a held recording may be waiting for exactly that plan.
    p, _ = _project(request, db, project_id, "viewer")
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, f"this needs the editor role in the workspace (you are {request.state.role})")
    job = jobs.get_job(db, p, job_id)
    was = job.status
    if was not in ("failed", jobs.HELD):
        billing.check_writable(db, db.get(Workspace, p.workspace_id))
    jobs.cancel(db, job)
    return _redirect(f"/p/{p.id}#recordings", {"failed": "Removed.", jobs.HELD: "Deleted the waiting recording."}
                     .get(was, "Stopped and removed the recording."))


# --- web: correcting ----------------------------------------------------------------------

@router.get("/p/{project_id}/t/{transcript_id}/correct", response_class=HTMLResponse)
def correct_page(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, check: str = "",
                 user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    if not correct.correctable(t):
        return _redirect(f"/p/{p.id}/t/{t.id}", "This transcript can't be corrected line by line.")
    access_log.record_request_view(db, request, t, ws.id)
    db.commit()
    lines = []
    for i, seg in enumerate(t.segments):
        flags = sorted({f for part in seg.get("parts") or [] for f in part.get("flags") or []})
        unsure = [(part.get("at", 0) + s, part.get("at", 0) + e)
                  for part in seg.get("parts") or [] for s, e in part.get("low") or []]
        lines.append({"i": i, "speaker": seg.get("speaker") or "", "text": seg["text"], "start_ms": seg.get("start_ms"),
                      "flags": [FLAG_TEXT.get(f, f) for f in flags],
                      "unsure": list(dict.fromkeys(w for s, e in sorted(unsure) if (w := seg["text"][s:e].strip()))),
                      "edited": bool(seg.get("edited")), "needs_check": bool(flags or unsure)})
    only = bool(check) and any(x["needs_check"] for x in lines)
    return _render(request, "correct.html", ws=ws, project=p, t=t, lines=lines, only_check=only,
                   speakers=correct.speakers(t), to_check=sum(x["needs_check"] for x in lines),
                   unnamed=any(re.fullmatch(r"Speaker \d+", s) for s in correct.speakers(t)))


@router.post("/p/{project_id}/t/{transcript_id}/lines/{index}")
def save_line(project_id: uuid.UUID, transcript_id: uuid.UUID, index: int, request: Request,
              text: str = Form(...), speaker: str = Form(""), check: str = Form(""),
              user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    back = f"/p/{p.id}/t/{t.id}/correct" + ("?check=1" if check else "")
    try:
        moved = correct.edit_line(db, t, index, text, speaker)
    except HTTPException as e:
        db.rollback()
        return _redirect(back + f"#line-{index}", str(e.detail)[:1].upper() + str(e.detail)[1:] + ".")
    db.commit()
    return _redirect(back + f"#line-{index}", _moved_notice(moved))


def _quote(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return "“" + (text if len(text) <= limit else text[:limit - 1].rstrip() + "…") + "”"


def _moved_notice(moved: correct.Moved) -> str | None:
    """Tell the person when a highlight's own words changed with their correction, or it found them again."""
    notes = []
    if len(moved.reworded) == 1:
        notes.append(f"A highlight on these words now reads {_quote(moved.reworded[0])}.")
    elif moved.reworded:
        notes.append(f"{len(moved.reworded)} highlights on these words now read as corrected.")
    if len(moved.unpinned) == 1:
        notes.append(f"The words of the highlight {_quote(moved.unpinned[0])} were removed or replaced, so it no longer "
                     "points at a place in the transcript. It is still listed with this interview's highlights.")
    elif moved.unpinned:
        notes.append(f"The words of {len(moved.unpinned)} highlights were removed or replaced, so they no longer point at a "
                     "place in the transcript. They are still listed with this interview's highlights.")
    if len(moved.repinned) == 1:
        notes.append(f"The highlight {_quote(moved.repinned[0])} points at its words in this line again.")
    elif moved.repinned:
        notes.append(f"{len(moved.repinned)} highlights point at their words in this line again.")
    return ("Saved. " + " ".join(notes)) if notes else None


@router.post("/p/{project_id}/t/{transcript_id}/speakers")
def rename_speaker(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, old: str = Form(...),
                   new: str = Form(...), user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    try:
        n = correct.rename_speaker(db, t, old, new)
    except HTTPException as e:
        db.rollback()
        return _redirect(f"/p/{p.id}/t/{t.id}/correct", str(e.detail)[:1].upper() + str(e.detail)[1:] + ".")
    db.commit()
    return _redirect(f"/p/{p.id}/t/{t.id}/correct", f"Renamed {old} on {n} line{'s' if n != 1 else ''}.")


# --- API ----------------------------------------------------------------------------------

@api_router.post("", status_code=202)
async def api_upload(request: Request, file: UploadFile = File(...), title: str = Form(""), participant: str = Form(""),
                     interview_date: str = Form(""), speakers: str = Form(""), language: str = Form(""),
                     project: Project = Depends(get_project), db: Session = SessionDep):
    """Upload an audio or video recording to be transcribed on this server. Returns the job; poll it until
    `status` is `done` (then `transcript_id` is set) or `failed` (then `error` says why). On a hosted plan it can
    also be `held`: kept and waiting for transcription hours or a plan (`error` says which)."""
    if not jobs.enabled():
        raise HTTPException(403, "transcribing recordings is off on this server (TRANSCRIBE=off)")
    job = await jobs.create_job(db, project, request.state.user, file, title=title, participant=participant,
                                interview_date=_date_or_none(interview_date), num_speakers=_int_or_none(speakers),
                                language=language)
    return jobs.as_dict(job)


@api_router.get("")
def api_list(project: Project = Depends(get_project), db: Session = SessionDep):
    """Recordings waiting, being transcribed, or failed."""
    return [jobs.as_dict(j) for j in jobs.jobs_for(db, project.id)]


@api_router.get("/{job_id}")
def api_get(job_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    return jobs.as_dict(jobs.get_job(db, project, job_id))


@api_router.delete("/{job_id}", status_code=204)
def api_delete(job_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    jobs.cancel(db, jobs.get_job(db, project, job_id))

import json
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import access_log, audit, recycle_bin, services
from app.api.deps import SessionDep, get_project
from app.importers.dovetail_csv import CsvImportError, import_dovetail_csv
from app.models import Highlight, Project, Tag, Transcript
from app.schemas import (HighlightIn, HighlightOut, HighlightUpdate, ImportReport, ProjectOut, ProjectUpdate, SearchHit,
                         TranscriptIn, TranscriptOut, TranscriptSummary, TranscriptUpdate, UploadResult)

router = APIRouter(prefix="/projects/{project_id}", tags=["projects"])


@router.get("", response_model=ProjectOut)
def get_project_(project: Project = Depends(get_project)):
    return project


@router.patch("", response_model=ProjectOut)
def update_project(body: ProjectUpdate, project: Project = Depends(get_project), db: Session = SessionDep):
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(project, k, v)
    db.commit()
    db.refresh(project)
    return project


@router.delete("", status_code=204)
def delete_project(request: Request, project: Project = Depends(get_project), db: Session = SessionDep):
    audit.record(db, "project.deleted", request=request, workspace_id=project.workspace_id, target=project.name,
                 project_id=str(project.id))
    recycle_bin.put(db, "project", project, actor=getattr(request.state, "user", None))
    db.commit()
    return Response(status_code=204)


# --- transcripts ---------------------------------------------------------------

@router.post("/transcripts", response_model=TranscriptOut, status_code=201)
def paste_transcript(body: TranscriptIn, project: Project = Depends(get_project), db: Session = SessionDep):
    t = services.transcript_from_paste(db, project, body.title, body.body, body.participant, body.interview_date,
                                       parse=body.parse)
    if body.recording_url:
        t.recording_url = body.recording_url
        db.commit()
        db.refresh(t)
    return t


@router.post("/transcripts/upload", response_model=TranscriptOut, status_code=201)
async def upload_transcript(
    file: UploadFile = File(...),
    title: str | None = Form(None),
    participant: str | None = Form(None, max_length=200),
    project: Project = Depends(get_project),
    db: Session = SessionDep,
):
    """Upload one transcript: .vtt, .srt, .txt, .md, .docx, .json or .csv (UTF-8 for text files).
    Without a title, the meeting title in the file is used, then the file name."""
    data = await file.read(services.MAX_UPLOAD_BYTES + 1)
    name = file.filename or "transcript"
    try:
        t, _ = services.transcript_from_upload(db, project, name, data, title, participant)
    except HTTPException as e:
        raise HTTPException(e.status_code, f"{name}: {e.detail}")
    return t


@router.post("/transcripts/upload-batch", response_model=list[UploadResult])
async def upload_transcripts(files: list[UploadFile] = File(...), project: Project = Depends(get_project),
                             db: Session = SessionDep):
    """Upload several transcripts at once. Each file succeeds or fails on its own."""
    results = []
    for f in files:
        r = services.upload_one(db, project, f.filename or "transcript", await f.read(services.MAX_UPLOAD_BYTES + 1))
        if r["ok"]:
            r["transcript"] = TranscriptSummary.model_validate(r["transcript"])
        results.append(UploadResult(**r))
    return results


@router.get("/transcripts", response_model=list[TranscriptSummary])
def list_transcripts(project: Project = Depends(get_project), db: Session = SessionDep):
    return db.scalars(select(Transcript).where(Transcript.project_id == project.id).order_by(Transcript.created_at.desc())).all()


def _transcript(db: Session, project: Project, transcript_id: uuid.UUID) -> Transcript:
    t = db.get(Transcript, transcript_id)
    if t is None or t.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    return t


@router.get("/transcripts/{transcript_id}", response_model=TranscriptOut)
def get_transcript(transcript_id: uuid.UUID, request: Request, project: Project = Depends(get_project),
                   db: Session = SessionDep):
    """One transcript with its full text. Each read is recorded in the workspace's transcript access log."""
    t = _transcript(db, project, transcript_id)
    access_log.record_request_view(db, request, t, project.workspace_id)
    db.commit()
    db.refresh(t)
    return t


@router.patch("/transcripts/{transcript_id}", response_model=TranscriptOut)
def update_transcript(transcript_id: uuid.UUID, body: TranscriptUpdate, project: Project = Depends(get_project),
                      db: Session = SessionDep):
    """Edit details, including the link to the team's own recording (recording_url; null removes it).
    The body is not editable, because highlights point into it by character offset."""
    t = _transcript(db, project, transcript_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(t, k, v)
    db.commit()
    db.refresh(t)
    return t


@router.delete("/transcripts/{transcript_id}", status_code=204)
def delete_transcript(transcript_id: uuid.UUID, request: Request, project: Project = Depends(get_project),
                      db: Session = SessionDep):
    """Deletes the transcript and the highlights anchored in it."""
    t = _transcript(db, project, transcript_id)
    audit.record(db, "transcript.deleted", request=request, workspace_id=project.workspace_id, target=t.title,
                 project=project.name)
    recycle_bin.put(db, "transcript", t, actor=getattr(request.state, "user", None))
    db.commit()
    return Response(status_code=204)


# --- highlights ----------------------------------------------------------------

@router.post("/highlights", response_model=HighlightOut, status_code=201)
def create_highlight(body: HighlightIn, project: Project = Depends(get_project), db: Session = SessionDep):
    t = _transcript(db, project, body.transcript_id)
    tags = services.usable_tags(db, project, body.tag_ids)
    return services.create_highlight(db, project, t, body.start_offset, body.end_offset, body.note, tags)


@router.get("/highlights", response_model=list[HighlightOut])
def list_highlights(tag_id: uuid.UUID | None = None, transcript_id: uuid.UUID | None = None,
                    untagged: bool = False, project: Project = Depends(get_project), db: Session = SessionDep):
    q = select(Highlight).where(Highlight.project_id == project.id)
    if tag_id is not None:
        q = q.where(Highlight.tags.any(Tag.id == tag_id))
    if transcript_id is not None:
        q = q.where(Highlight.transcript_id == transcript_id)
    if untagged:
        q = q.where(~Highlight.tags.any())
    return db.scalars(q.order_by(Highlight.transcript_id, Highlight.start_offset, Highlight.created_at)).all()


def _highlight(db: Session, project: Project, highlight_id: uuid.UUID) -> Highlight:
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id != project.id:
        raise HTTPException(404, "highlight not found")
    return h


@router.patch("/highlights/{highlight_id}", response_model=HighlightOut)
def update_highlight(highlight_id: uuid.UUID, body: HighlightUpdate, project: Project = Depends(get_project),
                     db: Session = SessionDep):
    h = _highlight(db, project, highlight_id)
    data = body.model_dump(exclude_unset=True)
    if "note" in data:
        h.note = (data["note"] or "").strip() or None
    if data.get("tag_ids") is not None:
        h.tags = services.usable_tags(db, project, data["tag_ids"])
    db.commit()
    db.refresh(h)
    return h


@router.delete("/highlights/{highlight_id}", status_code=204)
def delete_highlight(highlight_id: uuid.UUID, request: Request, project: Project = Depends(get_project),
                     db: Session = SessionDep):
    h = _highlight(db, project, highlight_id)
    audit.record(db, "highlight.deleted", request=request, workspace_id=project.workspace_id,
                 target=audit.preview(h.text), project=project.name)
    recycle_bin.put(db, "highlight", h, actor=getattr(request.state, "user", None))
    db.commit()
    return Response(status_code=204)


@router.put("/highlights/{highlight_id}/tags/{tag_id}", response_model=HighlightOut)
def tag_highlight(highlight_id: uuid.UUID, tag_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    h = _highlight(db, project, highlight_id)
    (tag,) = services.usable_tags(db, project, [tag_id])
    if tag not in h.tags:
        h.tags.append(tag)
        db.commit()
        db.refresh(h)
    return h


@router.delete("/highlights/{highlight_id}/tags/{tag_id}", response_model=HighlightOut)
def untag_highlight(highlight_id: uuid.UUID, tag_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    h = _highlight(db, project, highlight_id)
    h.tags = [t for t in h.tags if t.id != tag_id]
    db.commit()
    db.refresh(h)
    return h


# --- search and import -----------------------------------------------------------

@router.get("/search", response_model=list[SearchHit])
def search(q: str = Query(min_length=1, max_length=200), tag_id: uuid.UUID | None = None,
           limit: int = Query(20, ge=1, le=100), project: Project = Depends(get_project), db: Session = SessionDep):
    """Full-text search across transcripts and highlights (websearch syntax: "quoted", -exclude, or)."""
    return services.search(db, q, project_id=project.id, tag_id=tag_id, limit=limit)


@router.post("/imports/dovetail-csv", response_model=ImportReport)
async def import_dovetail(
    file: UploadFile = File(...),
    mapping: str | None = Form(None, description='Optional JSON, e.g. {"text": "Highlight", "tags": "Tags"}'),
    dry_run: bool = Form(False),
    project: Project = Depends(get_project),
    db: Session = SessionDep,
):
    """Import highlights from a Dovetail highlights CSV. Upload the matching transcripts first
    (Dovetail exports them as .vtt) so highlights can be anchored to their text."""
    try:
        overrides = json.loads(mapping) if mapping else None
        if overrides is not None and not (isinstance(overrides, dict) and all(isinstance(v, str) for v in overrides.values())):
            raise CsvImportError('mapping must be a JSON object of field -> column name')
    except json.JSONDecodeError:
        raise HTTPException(422, "mapping is not valid JSON")
    except CsvImportError as e:
        raise HTTPException(422, str(e))
    data = await file.read(20 * 1024 * 1024 + 1)
    try:
        return import_dovetail_csv(db, project, data, overrides, dry_run=dry_run)
    except CsvImportError as e:
        db.rollback()
        raise HTTPException(422, str(e))

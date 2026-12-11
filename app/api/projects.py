import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.deps import SessionDep, get_project
from app.importers.vtt import parse_vtt
from app.models import Highlight, Project, Tag, Transcript
from app.schemas import HighlightIn, HighlightOut, SearchHit, TranscriptIn, TranscriptOut, TranscriptSummary

router = APIRouter(prefix="/projects/{project_id}", tags=["projects"])

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # transcripts only; recordings are out of scope


@router.post("/transcripts", response_model=TranscriptOut, status_code=201)
def paste_transcript(body: TranscriptIn, project: Project = Depends(get_project), db: Session = SessionDep):
    t = Transcript(project_id=project.id, title=body.title, body=body.body, participant=body.participant,
                   interview_date=body.interview_date, source="paste")
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


@router.post("/transcripts/upload", response_model=TranscriptOut, status_code=201)
async def upload_transcript(
    file: UploadFile = File(...),
    title: str | None = Form(None),
    participant: str | None = Form(None),
    project: Project = Depends(get_project),
    db: Session = SessionDep,
):
    raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "transcript file too large")
    try:
        raw = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(415, "transcript must be UTF-8 text")
    name = file.filename or "transcript"
    segments = None
    if name.lower().endswith(".vtt") or raw.lstrip().startswith("WEBVTT"):
        body, segments = parse_vtt(raw)
    elif name.lower().endswith((".txt", ".md")):
        body = raw.strip()
    else:
        raise HTTPException(415, "supported formats: .vtt, .txt, .md")
    if not body:
        raise HTTPException(422, "transcript is empty")
    t = Transcript(project_id=project.id, title=title or name.rsplit(".", 1)[0], body=body, segments=segments,
                   participant=participant, source="upload", source_ref=name)
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


@router.get("/transcripts", response_model=list[TranscriptSummary])
def list_transcripts(project: Project = Depends(get_project), db: Session = SessionDep):
    return db.scalars(select(Transcript).where(Transcript.project_id == project.id).order_by(Transcript.created_at.desc())).all()


@router.get("/transcripts/{transcript_id}", response_model=TranscriptOut)
def get_transcript(transcript_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    t = db.get(Transcript, transcript_id)
    if t is None or t.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    return t


@router.post("/highlights", response_model=HighlightOut, status_code=201)
def create_highlight(body: HighlightIn, project: Project = Depends(get_project), db: Session = SessionDep):
    t = db.get(Transcript, body.transcript_id)
    if t is None or t.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    if body.end_offset <= body.start_offset or body.end_offset > len(t.body):
        raise HTTPException(422, "offsets out of range")
    tags = _project_tags(db, project, body.tag_ids)
    h = Highlight(project_id=project.id, transcript_id=t.id, start_offset=body.start_offset, end_offset=body.end_offset,
                  text=t.body[body.start_offset:body.end_offset], note=body.note, tags=tags)
    db.add(h)
    db.commit()
    db.refresh(h)
    return h


@router.get("/highlights", response_model=list[HighlightOut])
def list_highlights(tag_id: uuid.UUID | None = None, project: Project = Depends(get_project), db: Session = SessionDep):
    q = select(Highlight).where(Highlight.project_id == project.id)
    if tag_id is not None:
        q = q.where(Highlight.tags.any(Tag.id == tag_id))
    return db.scalars(q.order_by(Highlight.created_at)).all()


@router.put("/highlights/{highlight_id}/tags/{tag_id}", response_model=HighlightOut)
def tag_highlight(highlight_id: uuid.UUID, tag_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id != project.id:
        raise HTTPException(404, "highlight not found")
    (tag,) = _project_tags(db, project, [tag_id])
    if tag not in h.tags:
        h.tags.append(tag)
        db.commit()
        db.refresh(h)
    return h


@router.delete("/highlights/{highlight_id}/tags/{tag_id}", response_model=HighlightOut)
def untag_highlight(highlight_id: uuid.UUID, tag_id: uuid.UUID, project: Project = Depends(get_project), db: Session = SessionDep):
    h = db.get(Highlight, highlight_id)
    if h is None or h.project_id != project.id:
        raise HTTPException(404, "highlight not found")
    h.tags = [t for t in h.tags if t.id != tag_id]
    db.commit()
    db.refresh(h)
    return h


@router.get("/search", response_model=list[SearchHit])
def search(q: str = Query(min_length=1, max_length=200), limit: int = Query(20, ge=1, le=100),
           project: Project = Depends(get_project), db: Session = SessionDep):
    """Full-text search across transcripts and highlights (websearch syntax: "quoted", -exclude, or)."""
    sql = text("""
        WITH query AS (SELECT websearch_to_tsquery('english', :q) AS tsq)
        SELECT 'transcript' AS kind, t.id, t.title,
               ts_headline('english', t.body, query.tsq, 'MaxFragments=2,MinWords=5,MaxWords=20') AS snippet,
               ts_rank(t.search, query.tsq) AS rank
          FROM transcripts t, query
         WHERE t.project_id = :pid AND t.search @@ query.tsq
        UNION ALL
        SELECT 'highlight', h.id, left(h.text, 80),
               ts_headline('english', h.text || coalesce(' — ' || h.note, ''), query.tsq) AS snippet,
               ts_rank(h.search, query.tsq) * 1.2
          FROM highlights h, query
         WHERE h.project_id = :pid AND h.search @@ query.tsq
        ORDER BY rank DESC
        LIMIT :limit
    """)
    rows = db.execute(sql, {"q": q, "pid": project.id, "limit": limit}).mappings().all()
    return [SearchHit(**r) for r in rows]


def _project_tags(db: Session, project: Project, tag_ids: list[uuid.UUID]) -> list[Tag]:
    if not tag_ids:
        return []
    tags = db.scalars(select(Tag).where(Tag.id.in_(tag_ids))).all()
    usable = [t for t in tags if t.workspace_id == project.workspace_id and t.project_id in (None, project.id)]
    if len(usable) != len(set(tag_ids)):
        raise HTTPException(422, "unknown tag or tag not usable in this project")
    return usable

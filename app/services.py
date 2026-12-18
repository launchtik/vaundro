"""Logic shared by the JSON API and the web UI."""
import logging
import re
import uuid
from collections.abc import Sequence

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import webhooks  # noqa: F401  (registers the session hooks for webhooks and tagging rules)
from app.importers.common import safe_ms, clean_text
from app.importers.transcripts import ParsedTranscript, TranscriptFormatError, parse_file, parse_text
from app.models import Highlight, HighlightTag, Project, Tag, Transcript
from app.schemas import SearchHit
from app.textmatch import ms_at_offset

log = logging.getLogger("vaundro.upload")

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # transcripts only (uploads and pasted text); recordings are out of scope
MAX_PARTICIPANT = 200  # transcripts.participant is varchar(200)


def clean_participant(participant: str | None) -> str | None:
    """Spaces and NUL characters dropped, blank -> None, cut to what the column holds (as the web edit form does).
    The API refuses a longer name with a 422 before it gets here."""
    return clean_text(participant or "").strip()[:MAX_PARTICIPANT] or None


def add_transcript(db: Session, project: Project, title: str, parsed: ParsedTranscript, *, source: str,
                   source_ref: str | None = None, participant: str | None = None, interview_date=None,
                   import_batch_id=None) -> Transcript:
    guest = _single_guest(parsed.segments)
    t = Transcript(project_id=project.id, title=clean_text(title).strip()[:300] or "Transcript", body=parsed.body,
                   segments=parsed.segments,
                   participant=clean_participant(participant) or clean_participant(guest),
                   interview_date=interview_date, source=source,
                   source_ref=clean_text(source_ref) if source_ref else None, import_batch_id=import_batch_id)
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


def _single_guest(segments: list | None) -> str | None:
    """If a transcript has exactly two speakers and one looks like the interviewer, guess the other."""
    speakers = list(dict.fromkeys(s["speaker"] for s in segments or [] if s.get("speaker")))
    if len(speakers) != 2:
        return None
    hosts = [s for s in speakers if s.lower() in {"interviewer", "researcher", "host", "moderator", "me"}]
    return next((s for s in speakers if s not in hosts), None) if len(hosts) == 1 else None


def title_from_filename(filename: str) -> str:
    """'01-hana-kim_bakery.vtt' -> 'Hana Kim Bakery'; dashes inside dates like 2026-12-01 stay."""
    filename = filename.replace("%22", '"')  # browsers send a double quote in a file name as %22
    stem = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    stem = re.sub(r"^\d{1,3}[\s._-]+(?=\D)", "", stem)
    stem = re.sub(r"(?<!\d)[-_]+|[-_]+(?!\d)", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    if stem.islower():  # all lower-case file names read better with capitals: "Hana Kim Bakery"
        stem = " ".join(w[:1].upper() + w[1:] for w in stem.split(" "))
    return (stem[:1].upper() + stem[1:]) if stem else "Transcript"


class DuplicateTranscript(HTTPException):
    """The text is already in the project as ``existing``; send again with allow_duplicate to add it anyway."""
    def __init__(self, existing: Transcript):
        super().__init__(409, f"same text as “{existing.title}”, already in this project (id {existing.id}); "
                              "send it again with allow_duplicate to add it anyway")
        self.existing = existing


def _refuse_duplicate(db: Session, project: Project, body: str) -> None:
    from app import imports
    existing = imports.find_duplicate(db, project, body)
    if existing is not None:
        raise DuplicateTranscript(existing)


def transcript_from_upload(db: Session, project: Project, filename: str, data: bytes, title: str | None = None,
                           participant: str | None = None, allow_duplicate: bool = True) -> tuple[Transcript, str]:
    """Raises HTTPException with a message about the file (without its name: callers show the name).
    Without ``allow_duplicate``, text already in the project is refused with DuplicateTranscript (409)."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "transcript file is larger than 5 MB")
    try:
        parsed = parse_file(filename, data)
    except TranscriptFormatError as e:
        raise HTTPException(415, str(e))
    except Exception:  # a parser bug must not take the whole request (or a batch) down
        log.exception("could not parse uploaded transcript %r", filename)
        raise HTTPException(415, "this file could not be read as a transcript")
    if not allow_duplicate:
        _refuse_duplicate(db, project, parsed.body)
    title = (title or "").strip() or parsed.title or title_from_filename(filename)
    t = add_transcript(db, project, title, parsed, source="upload",
                       source_ref=filename, participant=participant, interview_date=parsed.interview_date)
    return t, parsed.fmt


def upload_one(db: Session, project: Project, filename: str, data: bytes) -> dict:
    """One file of a batch upload: {"filename", "ok", "format", "transcript"} or {"filename", "ok": False, "error"}.
    Never raises, so one bad file is reported on its own and the files around it still go in."""
    try:
        t, fmt = transcript_from_upload(db, project, filename, data)
        return {"filename": filename, "ok": True, "format": fmt, "transcript": t}
    except HTTPException as e:
        db.rollback()
        return {"filename": filename, "ok": False, "error": str(e.detail)}
    except Exception:
        db.rollback()
        log.exception("could not save uploaded transcript %r", filename)
        return {"filename": filename, "ok": False, "error": "this file could not be saved"}


def transcript_from_paste(db: Session, project: Project, title: str, body: str, participant: str | None = None,
                          interview_date=None, parse: bool = True, allow_duplicate: bool = True) -> Transcript:
    if len(body.encode("utf-8", "surrogatepass")) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The pasted text is larger than 5 MB. Split it, or save it as a file and upload it.")
    body = clean_text(body)
    parsed = parse_text(body) if parse else ParsedTranscript(body.strip(), None, "text")
    if not parsed.body.strip():
        raise HTTPException(422, "transcript is empty")
    if not allow_duplicate:
        _refuse_duplicate(db, project, parsed.body)
    return add_transcript(db, project, title, parsed, source="paste", participant=participant,
                          interview_date=interview_date)


def usable_tags(db: Session, project: Project, tag_ids: list[uuid.UUID]) -> list[Tag]:
    if not tag_ids:
        return []
    tags = db.scalars(select(Tag).where(Tag.id.in_(tag_ids))).all()
    usable = [t for t in tags if t.workspace_id == project.workspace_id and t.project_id in (None, project.id)]
    if len(usable) != len(set(tag_ids)):
        raise HTTPException(422, "unknown tag or tag not usable in this project")
    return usable


def natural_key(name: str) -> list:
    """Sort key that reads numbers as numbers, so "Tag 2" comes before "Tag 10" (not "Tag 1, Tag 10, Tag 11, Tag 2")."""
    return [int(part) if i % 2 else part for i, part in enumerate(re.split(r"(\d+)", name.casefold()))]


def sort_tags(tags) -> list[Tag]:
    """Tags in reading order: by name, case-insensitive, numbers in number order."""
    return sorted(tags, key=lambda t: natural_key(t.name))


def tags_for_project(db: Session, project: Project) -> list[Tag]:
    """Shared tags first, then the project's own, each in natural name order."""
    tags = db.scalars(select(Tag).where(Tag.workspace_id == project.workspace_id,
                                        (Tag.project_id.is_(None)) | (Tag.project_id == project.id))).all()
    return sorted(tags, key=lambda t: (t.project_id is not None, natural_key(t.name)))


def get_or_create_tag(db: Session, project: Project, name: str) -> Tag:
    name = name.strip()[:120]
    for t in tags_for_project(db, project):
        if t.name.lower() == name.lower():
            return t
    tag = Tag(workspace_id=project.workspace_id, project_id=project.id, name=name)
    db.add(tag)
    db.flush()
    return tag


def create_highlight(db: Session, project: Project, transcript: Transcript, start: int, end: int,
                     note: str | None = None, tags: list[Tag] | None = None) -> Highlight:
    if transcript.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    if start < 0 or end <= start or end > len(transcript.body):
        raise HTTPException(422, "offsets out of range")
    # Trim whitespace the reader's selection picked up at either end.
    while start < end and transcript.body[start].isspace():
        start += 1
    while end > start and transcript.body[end - 1].isspace():
        end -= 1
    if end <= start:
        raise HTTPException(422, "selection is empty")
    h = Highlight(project_id=project.id, transcript_id=transcript.id, start_offset=start, end_offset=end,
                  start_ms=safe_ms(ms_at_offset(transcript.segments, start)), text=transcript.body[start:end],
                  note=clean_text(note or "").strip() or None, tags=tags or [])
    db.add(h)
    db.commit()
    db.refresh(h)
    return h


def tag_counts(db: Session, workspace_id: uuid.UUID, project_id: uuid.UUID | None = None,
               hidden: Sequence[uuid.UUID] = ()) -> dict[uuid.UUID, int]:
    """Highlights per tag. ``hidden``: projects whose highlights aren't counted (auth.hidden_project_ids)."""
    q = (select(HighlightTag.tag_id, func.count()).join(Highlight, Highlight.id == HighlightTag.highlight_id)
         .join(Tag, Tag.id == HighlightTag.tag_id).where(Tag.workspace_id == workspace_id))
    if hidden:
        q = q.where(Highlight.project_id.notin_(list(hidden)))
    if project_id is not None:
        q = q.where(Highlight.project_id == project_id)
    return dict(db.execute(q.group_by(HighlightTag.tag_id)).all())


_SEARCH_SQL = """
    WITH query AS (SELECT websearch_to_tsquery('english', :q) AS tsq)
    SELECT * FROM (
        SELECT 'transcript' AS kind, t.id, t.project_id, t.id AS transcript_id, t.title,
               ts_headline('english', t.body, query.tsq,
                           'MaxFragments=2,MinWords=5,MaxWords=20,StartSel=<mark>,StopSel=</mark>') AS snippet,
               ts_rank(t.search, query.tsq) AS rank
          FROM transcripts t JOIN projects p ON p.id = t.project_id, query
         WHERE {scope} AND p.id <> ALL(CAST(:hidden AS uuid[])) AND t.search @@ query.tsq AND NOT :tagged_only
           AND t.archived_at IS NULL
        UNION ALL
        SELECT 'highlight', h.id, h.project_id, h.transcript_id, left(h.text, 80),
               ts_headline('english', h.text || coalesce(' / ' || h.note, ''), query.tsq,
                           'HighlightAll=true,StartSel=<mark>,StopSel=</mark>') AS snippet,
               ts_rank(h.search, query.tsq) * 1.2
          FROM highlights h JOIN projects p ON p.id = h.project_id, query
         WHERE {scope} AND p.id <> ALL(CAST(:hidden AS uuid[])) AND h.search @@ query.tsq
           AND NOT EXISTS (SELECT 1 FROM transcripts a WHERE a.id = h.transcript_id AND a.archived_at IS NOT NULL)
           AND (CAST(:tag_id AS uuid) IS NULL
                OR EXISTS (SELECT 1 FROM highlight_tags ht WHERE ht.highlight_id = h.id AND ht.tag_id = CAST(:tag_id AS uuid)))
    ) hits
    ORDER BY rank DESC
    LIMIT :limit
"""


def search(db: Session, q: str, *, project_id: uuid.UUID | None = None, workspace_id: uuid.UUID | None = None,
           tag_id: uuid.UUID | None = None, limit: int = 20, hidden: Sequence[uuid.UUID] = ()) -> list[SearchHit]:
    """Full-text search over transcripts and highlights (websearch syntax: "quoted", -exclude, or).

    Snippets are HTML-escaped text with <mark> around matches, safe to render as-is.
    With tag_id, only highlights carrying that tag are returned. Projects in ``hidden`` are left out
    (private ones the reader may not see; auth.hidden_project_ids).
    """
    if (project_id is None) == (workspace_id is None):
        raise ValueError("pass exactly one of project_id or workspace_id")
    scope = "p.id = :scope" if project_id else "p.workspace_id = :scope"
    params = {"q": q, "scope": project_id or workspace_id, "limit": limit, "tag_id": tag_id,
              "tagged_only": tag_id is not None, "hidden": list(hidden)}
    rows = db.execute(text(_SEARCH_SQL.format(scope=scope)), params).mappings().all()
    return [SearchHit(**{**r, "snippet": _safe_snippet(r["snippet"])}) for r in rows]


def _safe_snippet(snippet: str) -> str:
    from markupsafe import escape
    return str(escape(snippet)).replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>")

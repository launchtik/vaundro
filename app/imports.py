"""Duplicate-safe imports (master plan step 84a, docs/imports.md).

Every upload of interviews and every Dovetail CSV import is one ``ImportBatch``. Its report says what was imported,
what was skipped as a duplicate (and the interview or highlight it duplicates), every file or row that failed and why,
and which Dovetail highlights could not be placed in an interview. Undo puts everything the batch made into the
recycle bin, so an undo can itself be taken back item by item from the bin.

Duplicates. An interview is a duplicate when its text, with spaces and case evened out, is the same as an
interview's already in the project (``transcripts.body_hash``, computed by Postgres) or as another file's in the same
upload. A duplicate is held back with a warning and never added silently; ticking "Add anyway" (``duplicates=allow``
in the API) adds it on purpose. An interview with the same file name or title but different text is only noted.

Preview. When an upload holds a duplicate, or someone asks for a preview, nothing is added yet: the files wait in
``import_staged_files`` (for ``STAGE_HOURS`` at most) and the preview page shows each one with its speakers, length
and any warning. Importing or cancelling deletes the waiting files.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app import audit, recycle_bin
from app.importers.common import clean_text
from app.importers.transcripts import ParsedTranscript, TranscriptFormatError, parse_text
from app.models import (Comment, Highlight, HighlightTag, ImportBatch, ImportStagedFile, Project, Tag, Transcript,
                        User)

log = logging.getLogger("vaundro.imports")

STAGE_HOURS = 24
MAX_FILE_BYTES = 5 * 1024 * 1024  # the same limit as services.MAX_UPLOAD_BYTES
MAX_REPORT_ROWS = 500             # rows of each list kept in a batch's report
# Postgres makes the hash for stored interviews (migration 0047) and for new text, so the two always agree.
_HASHES = text(r"SELECT md5(lower(btrim(regexp_replace(b, '\s+', ' ', 'g')))) FROM unnest(CAST(:bodies AS text[])) b")


# --- reading an upload -----------------------------------------------------------------------------------------

@dataclass
class Item:
    """One file (or pasted text) of an upload, read but not saved."""
    position: int
    filename: str
    parsed: ParsedTranscript | None = None
    error: str | None = None
    title: str = ""
    participant: str | None = None
    interview_date: date | None = None
    pasted: bool = False
    body_hash: str | None = None
    duplicate_of: Transcript | None = None  # an interview already in the project with the same text
    repeat_of: int | None = None            # position of an earlier file in this upload with the same text
    same_name: Transcript | None = None     # an interview with this file name or title, other text
    data: bytes = b""

    @property
    def ok(self) -> bool:
        return self.parsed is not None

    @property
    def duplicate(self) -> bool:
        return self.duplicate_of is not None or self.repeat_of is not None

    @property
    def speakers(self) -> list[str]:
        segs = self.parsed.segments if self.parsed else None
        return list(dict.fromkeys(s["speaker"] for s in segs or [] if s.get("speaker")))

    @property
    def length_ms(self) -> int | None:
        segs = self.parsed.segments if self.parsed else None
        ends = [s.get("end_ms") or s.get("start_ms") for s in segs or []]
        ends = [e for e in ends if isinstance(e, int)]
        return max(ends) if ends else None

    @property
    def has_times(self) -> bool:
        return self.length_ms is not None

    def warning(self, filenames: dict[int, str]) -> str | None:
        if self.duplicate_of is not None:
            d = self.duplicate_of.created_at
            when = f"{d.day} {d:%b %Y}" if d else ""
            return (f"Same text as “{self.duplicate_of.title}”, already in this project"
                    + (f" (added {when})" if when else "") + ".")
        if self.repeat_of is not None:
            return f"Same text as {filenames.get(self.repeat_of, 'another file')} in this upload."
        if self.same_name is not None:
            return f"An interview called “{self.same_name.title}” is already here, with different text."
        return None


def title_for(filename: str, parsed: ParsedTranscript | None, title: str | None = None) -> str:
    from app.services import title_from_filename
    return clean_text((title or "").strip() or (parsed.title if parsed else None) or title_from_filename(filename)
                      ).strip()[:300] or "Transcript"


def read(position: int, filename: str, data: bytes, *, title: str | None = None, participant: str | None = None,
         interview_date: date | None = None, pasted: bool = False) -> Item:
    """Parse one file. Never raises: a file that can't be read gets ``error`` with the reason in plain words."""
    filename = clean_text(filename or "").strip()[:500] or "transcript"
    it = Item(position, filename, participant=participant, interview_date=interview_date, pasted=pasted, data=data)
    if len(data) > MAX_FILE_BYTES:
        it.error = "transcript file is larger than 5 MB" if not pasted else "the pasted text is larger than 5 MB"
        return it
    try:
        if pasted:
            body = clean_text(data.decode("utf-8"))
            parsed = parse_text(body)
            if not parsed.body.strip():
                raise TranscriptFormatError("transcript is empty")
        else:
            from app import services  # services.parse_file, so the single upload and batches read files alike
            parsed = services.parse_file(filename, data)
    except TranscriptFormatError as e:
        it.error = str(e)
    except Exception:  # a parser bug must not take the whole upload down
        log.exception("could not parse uploaded transcript %r", filename)
        it.error = "this file could not be read as a transcript"
    else:
        it.parsed = parsed
        if not pasted and interview_date is None:
            it.interview_date = parsed.interview_date
    it.title = title_for(filename, it.parsed, title)
    return it


def hashes(db: Session, bodies: list[str]) -> list[str]:
    return list(db.scalars(_HASHES, {"bodies": bodies})) if bodies else []


def find_duplicate(db: Session, project: Project, body: str) -> Transcript | None:
    """An interview in the project with the same text as ``body`` (spaces and case evened out)."""
    (h,) = hashes(db, [body])
    return db.scalar(select(Transcript).where(Transcript.project_id == project.id, Transcript.body_hash == h)
                     .order_by(Transcript.created_at).limit(1))


def check(db: Session, project: Project, items: list[Item]) -> None:
    """Mark duplicates (in the project, or earlier in this upload) and same-name interviews."""
    ok = [it for it in items if it.ok]
    for it, h in zip(ok, hashes(db, [it.parsed.body for it in ok])):
        it.body_hash = h
    found = {}
    if ok:
        for t in db.scalars(select(Transcript).where(Transcript.project_id == project.id,
                                                     Transcript.body_hash.in_({it.body_hash for it in ok}))
                            .order_by(Transcript.created_at)):
            found.setdefault(t.body_hash, t)
    seen: dict[str, int] = {}
    names = {clean_text(n).lower() for it in ok for n in (it.filename, it.title)} - {""}
    same = {}
    if names:
        for t in db.scalars(select(Transcript).where(Transcript.project_id == project.id).where(
                func.lower(Transcript.title).in_(names) | func.lower(Transcript.source_ref).in_(names))):
            for key in {t.title.lower(), (t.source_ref or "").lower()} - {""}:
                same.setdefault(key, t)
    for it in ok:
        it.duplicate_of, it.repeat_of, it.same_name = found.get(it.body_hash), None, None
        if it.duplicate_of is None and it.body_hash in seen:
            it.repeat_of = seen[it.body_hash]
        seen.setdefault(it.body_hash, it.position)
        if not it.duplicate:
            it.same_name = same.get(clean_text(it.filename).lower()) or same.get(it.title.lower())


def needs_decision(items: list[Item]) -> bool:
    return any(it.duplicate for it in items)


# --- saving ------------------------------------------------------------------------------------------------------

def new_batch(db: Session, project: Project, kind: str, label: str, user: User | None,
              status: str = "done") -> ImportBatch:
    b = ImportBatch(id=uuid.uuid4(), project_id=project.id, kind=kind, label=clean_text(label)[:300], status=status,
                    report={}, created_by=user.id if user else None)
    db.add(b)
    db.flush()
    return b


def batch_label(filenames: list[str]) -> str:
    if not filenames:
        return ""
    if len(filenames) == 1:
        return filenames[0]
    return f"{filenames[0]} and {len(filenames) - 1} more"


def _fmt_entry(it: Item) -> dict:
    return {"filename": it.filename, "title": it.title, "format": it.parsed.fmt if it.parsed else None,
            "speakers": it.speakers[:12], "length_ms": it.length_ms}


def save(db: Session, project: Project, batch: ImportBatch, items: list[Item], *,
         include: set[int] | None = None) -> dict:
    """Add the files of an upload. A duplicate is added only when its position is in ``include`` (``include=None``
    adds every file that isn't a duplicate). Fills and returns ``batch.report``. Commits per file, like before:
    one file failing never loses the others."""
    from app.services import add_transcript
    filenames = {it.position: it.filename for it in items}
    report: dict = {"imported": [], "skipped": [], "failed": []}
    db.commit()  # the batch itself first: a file that fails to save rolls back only its own work
    for it in items:
        if not it.ok:
            report["failed"].append({"filename": it.filename, "position": it.position, "reason": _reason(it.error)})
            continue
        wanted = (include is None and not it.duplicate) or (include is not None and it.position in include)
        if not wanted:
            entry = {"filename": it.filename, "title": it.title, "position": it.position,
                     "reason": it.warning(filenames) or "Not chosen in the preview."}
            if it.duplicate_of is not None:
                entry["existing_id"], entry["existing_title"] = str(it.duplicate_of.id), it.duplicate_of.title
            report["skipped"].append(entry)
            continue
        try:
            t = add_transcript(db, project, it.title, it.parsed, source="paste" if it.pasted else "upload",
                               source_ref=None if it.pasted else it.filename, participant=it.participant,
                               interview_date=it.interview_date, import_batch_id=batch.id)
        except Exception:
            db.rollback()
            log.exception("could not save uploaded transcript %r", it.filename)
            report["failed"].append({"filename": it.filename, "position": it.position,
                                     "reason": "This file could not be saved."})
            continue
        entry = _fmt_entry(it) | {"id": str(t.id), "duplicate": it.duplicate, "position": it.position}
        if it.duplicate:
            entry["note"] = it.warning(filenames) + " Added anyway."
        elif it.same_name is not None:
            entry["note"] = it.warning(filenames)
        report["imported"].append(entry)
    batch.report = _trim(report)
    batch.status = "done"
    db.query(ImportStagedFile).filter(ImportStagedFile.batch_id == batch.id).delete()
    db.commit()
    return batch.report


def _reason(error: str | None) -> str:
    e = (error or "it could not be read").strip()
    return e[:1].upper() + e[1:] + ("" if e.endswith(".") else ".")


def _trim(report: dict) -> dict:
    out = {}
    for k, v in report.items():
        if isinstance(v, list) and len(v) > MAX_REPORT_ROWS:
            out[k] = v[:MAX_REPORT_ROWS]
            out[f"{k}_more"] = len(v) - MAX_REPORT_ROWS
        else:
            out[k] = v
    return out


def record_csv(db: Session, batch: ImportBatch, report) -> None:
    """Keep a Dovetail import's report (ImportReport) on its batch. The caller commits."""
    data = report.model_dump(mode="json")
    data.pop("dry_run", None)
    batch.report = _trim(data)
    batch.status = "done"


def stage(db: Session, project: Project, batch: ImportBatch, items: list[Item]) -> None:
    """Keep the files of an upload that waits for a decision (the preview page). The caller commits."""
    purge_stale(db)
    for it in items:
        db.add(ImportStagedFile(batch_id=batch.id, position=it.position, filename=it.filename[:500], data=it.data,
                                title=it.title if it.pasted else None, participant=it.participant,
                                interview_date=it.interview_date if it.pasted else None, pasted=it.pasted))
    batch.status = "preview"
    batch.report = {"waiting": len(items)}


def staged(db: Session, project: Project, batch: ImportBatch) -> list[Item]:
    """The waiting files of a batch, read again and checked against the project as it is now."""
    items = []
    for f in db.scalars(select(ImportStagedFile).where(ImportStagedFile.batch_id == batch.id)
                        .order_by(ImportStagedFile.position)):
        items.append(read(f.position, f.filename, f.data, title=f.title, participant=f.participant,
                          interview_date=f.interview_date, pasted=f.pasted))
    check(db, project, items)
    return items


def cancel(db: Session, batch: ImportBatch) -> None:
    db.query(ImportStagedFile).filter(ImportStagedFile.batch_id == batch.id).delete()
    batch.status = "cancelled"
    batch.report = {"cancelled": True}


def purge_stale(db: Session) -> int:
    """Waiting files are kept for STAGE_HOURS at most: an import nobody finished is cancelled."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=STAGE_HOURS)
    ids = list(db.scalars(select(ImportBatch.id).where(ImportBatch.status == "preview",
                                                       ImportBatch.created_at < cutoff)))
    if ids:
        db.execute(delete(ImportStagedFile).where(ImportStagedFile.batch_id.in_(ids)))
        db.execute(update(ImportBatch).where(ImportBatch.id.in_(ids))
                   .values(status="cancelled", report={"cancelled": True, "expired": True}))
    return len(ids)


# --- reading batches -----------------------------------------------------------------------------------------------

def get(db: Session, project: Project, batch_id: uuid.UUID) -> ImportBatch:
    b = db.get(ImportBatch, batch_id)
    if b is None or b.project_id != project.id:
        raise HTTPException(404, "import not found")
    return b


def for_project(db: Session, project: Project, limit: int = 100) -> list[ImportBatch]:
    purge_stale(db)
    return list(db.scalars(select(ImportBatch).where(ImportBatch.project_id == project.id,
                                                     ImportBatch.status != "cancelled")
                           .order_by(ImportBatch.created_at.desc()).limit(limit)))


@dataclass
class Contents:
    """What of a batch is still in the project, and what was added to it since."""
    transcripts: list[Transcript] = field(default_factory=list)
    highlights: list[Highlight] = field(default_factory=list)
    tags: list[Tag] = field(default_factory=list)
    later_highlights: int = 0   # made since on this batch's interviews, by people or by another import
    comments: int = 0           # on this batch's interviews and highlights

    @property
    def empty(self) -> bool:
        return not (self.transcripts or self.highlights)


def contents(db: Session, batch: ImportBatch) -> Contents:
    c = Contents()
    c.transcripts = list(db.scalars(select(Transcript).where(Transcript.import_batch_id == batch.id)
                                    .order_by(Transcript.created_at)))
    c.highlights = list(db.scalars(select(Highlight).where(Highlight.import_batch_id == batch.id)
                                   .order_by(Highlight.created_at)))
    c.tags = list(db.scalars(select(Tag).where(Tag.import_batch_id == batch.id)))
    t_ids = [t.id for t in c.transcripts]
    h_ids = [h.id for h in c.highlights]
    if t_ids:
        c.later_highlights = db.scalar(select(func.count()).select_from(Highlight).where(
            Highlight.transcript_id.in_(t_ids),
            (Highlight.import_batch_id.is_(None)) | (Highlight.import_batch_id != batch.id))) or 0
    if t_ids or h_ids:
        c.comments = db.scalar(select(func.count()).select_from(Comment).where(
            Comment.transcript_id.in_(t_ids) | Comment.highlight_id.in_(h_ids)
            | Comment.highlight_id.in_(select(Highlight.id).where(Highlight.transcript_id.in_(t_ids))))) or 0
    return c


# --- undo ------------------------------------------------------------------------------------------------------------

class UndoError(ValueError):
    pass


def undo(db: Session, project: Project, batch: ImportBatch, *, actor: User | None = None, request=None) -> dict:
    """Put everything the batch made into the recycle bin: its interviews (with any highlights made on them since),
    its highlights, and the tags it made that no highlight uses any more. The caller commits."""
    if batch.status != "done":
        raise UndoError("This import has already been undone." if batch.status == "undone"
                        else "This import was never finished, so there is nothing to undo.")
    c = contents(db, batch)
    moved = {"interviews": 0, "highlights": 0, "tags": 0}
    for t in c.transcripts:
        recycle_bin.put(db, "transcript", t, actor=actor)
        moved["interviews"] += 1
    gone_with_interviews = {t.id for t in c.transcripts}
    for h in c.highlights:
        if h.transcript_id in gone_with_interviews or db.get(Highlight, h.id) is None:
            continue
        recycle_bin.put(db, "highlight", h, actor=actor)
        moved["highlights"] += 1
    for tag in c.tags:
        if db.get(Tag, tag.id) is None:
            continue
        used = db.scalar(select(func.count()).select_from(HighlightTag).where(HighlightTag.tag_id == tag.id)) or 0
        if not used:
            recycle_bin.put(db, "tag", tag, actor=actor)
            moved["tags"] += 1
    batch.status = "undone"
    batch.undone_at = datetime.now(timezone.utc)
    batch.undone_by = actor.id if actor else None
    batch.report = dict(batch.report or {}) | {"undo": moved}
    audit.record(db, "import.undone", request=request, actor=actor, workspace_id=project.workspace_id,
                 target=batch.label or None, project=project.name, **moved)
    return moved


def summary(batch: ImportBatch) -> str:
    """'3 interviews' / '120 highlights, 4 skipped'."""
    r = batch.report or {}
    if batch.kind == "interviews":
        n, s, f = len(r.get("imported", [])), len(r.get("skipped", [])), len(r.get("failed", []))
        parts = [f"{n} interview{'s' if n != 1 else ''}"]
    else:
        n, s, f = r.get("created", 0), r.get("skipped_duplicates", 0), len(r.get("errors", []))
        parts = [f"{n} highlight{'s' if n != 1 else ''}"]
        if r.get("unlinked"):
            parts.append(f"{r['unlinked']} not placed")
    if s:
        parts.append(f"{s} skipped as duplicate{'s' if s != 1 else ''}")
    if f:
        parts.append(f"{f} failed")
    return ", ".join(parts)


def length_text(ms: int | None) -> str:
    if not ms:
        return ""
    m, s = divmod(ms // 1000, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

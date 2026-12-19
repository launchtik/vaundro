"""Import highlights from a Dovetail CSV export.

Dovetail has no portable full export; its per-project highlights CSV is what
users can get (see CLAUDE.md, "Dovetail import"). We have not seen a real file
yet, so the column names are guesses kept in HEADER_ALIASES, and the caller can
pass an explicit mapping. Every row becomes a highlight in the project. When a
row names a transcript that exists in the project (or its quote appears in
exactly one transcript), the highlight is anchored to that text span.
"""
import csv
import hashlib
import io
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.importers.common import decode_text, safe_ms, time_to_ms
from app.models import Highlight, ImportBatch, Project, Tag, Transcript
from app.schemas import ImportDuplicate, ImportReport, ImportRowError, ImportSource, ImportUnmatched
from app.textmatch import find_span, ms_at_offset

SOURCE = "dovetail_csv"

# field -> accepted header names (compared after normalising case, spaces, _ and -).
HEADER_ALIASES: dict[str, list[str]] = {
    "text": ["highlight", "highlight text", "highlight content", "text", "content", "quote", "excerpt", "body"],
    "title": ["title", "highlight title", "name", "summary"],
    "tags": ["tags", "tag", "tag names", "tag name", "labels", "label", "themes"],
    "transcript": ["note", "note title", "note name", "source", "source title", "document", "document title",
                   "data", "data title", "transcript", "transcript title", "interview", "file", "file name"],
    "note": ["description", "notes", "comment", "comments", "memo"],
    "participant": ["participant", "participants", "person", "customer", "interviewee", "speaker"],
    "id": ["id", "highlight id", "uuid"],
    "url": ["url", "link", "highlight url", "highlight link"],
    "created": ["created", "created at", "created date", "date"],
    "start": ["start", "start time", "timestamp", "start timestamp", "starts at", "time"],
    "end": ["end", "end time", "end timestamp", "ends at"],
}
FIELDS = list(HEADER_ALIASES)
MAX_BYTES = 20 * 1024 * 1024


class CsvImportError(ValueError):
    """The API returns the message as it is. ``web`` is the same problem in plain words for the import page, which
    has form fields for the column names instead of a JSON mapping."""
    def __init__(self, message: str, web: str | None = None):
        super().__init__(message)
        self.web = web


def _norm(header: str) -> str:
    return re.sub(r"[\s_\-]+", " ", header.strip().lower()).strip()


def detect_mapping(headers: list[str], overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Map our fields to the file's headers. Overrides win and must name real headers."""
    by_norm = {_norm(h): h for h in headers if h}
    mapping: dict[str, str] = {}
    for fld, header in (overrides or {}).items():
        if fld not in HEADER_ALIASES:
            raise CsvImportError(f"unknown field '{fld}' in mapping; fields are: {', '.join(FIELDS)}")
        if header not in headers:
            raise CsvImportError(f"mapping for '{fld}' names column '{header}', which is not in the file; "
                                 f"columns found: {', '.join(headers)}",
                                 web=f"This file has no column called “{header}”. "
                                     f"Its columns are: {', '.join(h for h in headers if h)}.")
        mapping[fld] = header
    used = set(mapping.values())
    for fld, aliases in HEADER_ALIASES.items():
        if fld in mapping:
            continue
        for alias in aliases:
            h = by_norm.get(alias)
            if h and h not in used:
                mapping[fld] = h
                used.add(h)
                break
    if "text" not in mapping:
        found = ", ".join(h for h in headers if h)
        raise CsvImportError(
            "could not find the highlight text column. Columns found: " + found
            + ". Accepted names: " + ", ".join(HEADER_ALIASES["text"])
            + '. Or send a mapping such as {"text": "Your column"}.',
            web="Couldn't find the highlight text column. This file's columns are: " + found
                + ". Under Highlight text below, choose the one that holds the quotes.")
    return mapping


def read_csv(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    headers, rows, _ = _read_csv(data)
    return headers, rows


def _read_csv(data: bytes) -> tuple[list[str], list[dict[str, str]], dict[int, str]]:
    """Headers, rows, and the rows (1-based) whose number of cells differs from the header's, with a message.
    A row like that usually means a stray quote or comma, so its cells can't be trusted to be in their columns."""
    if len(data) > MAX_BYTES:
        raise CsvImportError("CSV is larger than 20 MB")
    try:
        text = decode_text(data)
    except UnicodeDecodeError:
        raise CsvImportError("CSV is not UTF-8; export it again as UTF-8")
    if not text.strip():
        raise CsvImportError("CSV is empty")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        return _read_rows(text, dialect)
    except csv.Error:  # e.g. a cell bigger than the field limit set in app/importers/common.py
        raise CsvImportError("CSV could not be read; export it again as a plain UTF-8 CSV")


def _read_rows(text: str, dialect) -> tuple[list[str], list[dict[str, str]], dict[int, str]]:
    reader = csv.DictReader(io.StringIO(text, newline=""), dialect=dialect)
    headers = [h.strip() if h else "" for h in (reader.fieldnames or [])]
    if not any(headers):
        raise CsvImportError("CSV has no header row")
    reader.fieldnames = headers
    rows, misshapen = [], {}
    for raw in reader:
        extra = raw.get(None) or []
        missing = sum(1 for k, v in raw.items() if k is not None and v is None)
        if extra or missing:
            cells = len(headers) + len(extra) - missing
            misshapen[len(rows) + 1] = (f"has {cells} cell{'s' if cells != 1 else ''} but the header has "
                                        f"{len(headers)}, so a quote or comma is probably out of place; row skipped")
        rows.append({k: (v or "").strip() if isinstance(v, str) else "" for k, v in raw.items() if k is not None})
    return headers, rows, misshapen


def split_tags(cell: str) -> list[str]:
    if not cell:
        return []
    parts = re.split(r"[;|\n]", cell) if re.search(r"[;|\n]", cell) else cell.split(",")
    seen: dict[str, str] = {}
    for p in parts:
        name = p.strip().strip('"').strip()[:120]
        if name and name.lower() not in seen:
            seen[name.lower()] = name
    return list(seen.values())


@dataclass
class _TagCache:
    db: Session
    project: Project
    by_name: dict[str, Tag] = field(default_factory=dict)
    created: list[str] = field(default_factory=list)

    def __post_init__(self):
        tags = self.db.scalars(select(Tag).where(Tag.workspace_id == self.project.workspace_id,
                                                 (Tag.project_id.is_(None)) | (Tag.project_id == self.project.id))).all()
        # Project tags win over workspace tags with the same name.
        for t in sorted(tags, key=lambda t: t.project_id is not None):
            self.by_name[t.name.lower()] = t

    batch_id: uuid.UUID | None = None

    def get(self, name: str) -> Tag:
        tag = self.by_name.get(name.lower())
        if tag is None:
            tag = Tag(id=uuid.uuid4(), workspace_id=self.project.workspace_id, project_id=self.project.id, name=name,
                      import_batch_id=self.batch_id)
            self.db.add(tag)
            self.by_name[name.lower()] = tag
            self.created.append(name)
        return tag


def _norm_title(s: str) -> str:
    s = re.sub(r"\.(vtt|srt|txt|md|docx)$", "", s.strip().lower())
    return re.sub(r"\s+", " ", s)


def _time(value: str) -> int | None:
    """A start or end time from the CSV: '00:01:02', '1:02', '62.5' (seconds) or '62500ms'."""
    v = (value or "").strip()
    if not v:
        return None
    if re.fullmatch(r"\d+(\.\d+)?\s*ms", v):
        return safe_ms(float(v[:-2].strip()))  # safe_ms drops inf (a 400-digit number)
    if re.fullmatch(r"\d+(\.\d+)?\s*s?", v):
        return safe_ms(float(v.rstrip("s").strip()) * 1000)
    return time_to_ms(v)


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def import_dovetail_csv(db: Session, project: Project, data: bytes, mapping: dict[str, str] | None = None,
                        dry_run: bool = False, *, allow_duplicates: bool = False,
                        source_map: dict[str, str] | None = None, batch: ImportBatch | None = None) -> ImportReport:
    """Import (or with ``dry_run``, preview) the highlights in a Dovetail CSV.

    Duplicates (a row imported before, by its Dovetail id or else by its source and quote, or a row repeated in
    the file) are skipped with a warning; ``allow_duplicates`` imports them anyway. ``source_map``
    names, for a source in the CSV's transcript column, the id of the interview its rows belong to (for sources
    whose name doesn't match an interview's title). With ``batch``, the highlights and new tags remember it,
    so the whole import can be undone."""
    headers, rows, misshapen = _read_csv(data)
    m = detect_mapping(headers, mapping)
    col = lambda row, fld: row.get(m[fld], "") if fld in m else ""  # noqa: E731

    transcripts = db.scalars(select(Transcript).where(Transcript.project_id == project.id)).all()
    by_id = {str(t.id): t for t in transcripts}
    # Several transcripts can share a title (or file name): a row naming it is anchored only if its quote is in
    # exactly one of them, as with rows that name no transcript.
    by_title: dict[str, list[Transcript]] = {}
    for t in transcripts:
        for name in {_norm_title(t.title), _norm_title(t.source_ref or "")} - {""}:
            by_title.setdefault(name, []).append(t)
    chosen: dict[str, Transcript] = {}
    for name, tid in (source_map or {}).items():
        t = by_id.get(str(tid).strip())
        if t is not None and _norm_title(name):
            chosen[_norm_title(name)] = t
    existing_refs = {ref: hid for ref, hid in db.execute(select(Highlight.source_ref, Highlight.id).where(
        Highlight.project_id == project.id, Highlight.source == SOURCE, Highlight.source_ref.is_not(None)))}
    tags = _TagCache(db, project, batch_id=batch.id if batch is not None else None)
    normalized: dict = {}   # transcript bodies, normalized once for the whole file
    file_refs: dict[str, int] = {}
    sources: dict[str, ImportSource] = {}

    report = ImportReport(dry_run=dry_run, rows=len(rows), created=0, skipped_duplicates=0, linked_to_transcript=0,
                          unlinked=0, tags_created=[], mapping=m,
                          unmapped_headers=[h for h in headers if h and h not in m.values()], errors=[],
                          batch_id=batch.id if batch is not None else None)
    for n, row in enumerate(rows, start=1):
        if n in misshapen:
            report.errors.append(ImportRowError(row=n, message=misshapen[n]))
            continue
        text = col(row, "text")
        if not text:
            if any(row.values()):
                report.errors.append(ImportRowError(row=n, message=f"empty '{m['text']}' cell; row skipped"))
            continue
        tname = col(row, "transcript")
        ref = col(row, "id") or hashlib.sha1(f"{_norm_title(tname)}\x1f{text}".encode()).hexdigest()
        dup = None
        if ref in existing_refs:
            dup = ImportDuplicate(row=n, message="imported before", existing_highlight_id=existing_refs[ref])
        elif ref in file_refs:
            dup = ImportDuplicate(row=n, message=f"same highlight as row {file_refs[ref]}")
        file_refs.setdefault(ref, n)

        transcript, span, why = None, None, None
        src = sources.get(_norm_title(tname)) if tname else None
        if tname and src is None:
            src = sources[_norm_title(tname)] = ImportSource(name=tname, rows=0, placed=0)
        if src is not None:
            src.rows += 1
        if tname and _norm_title(tname) in chosen:
            candidates = [chosen[_norm_title(tname)]]
        else:
            candidates = by_title.get(_norm_title(tname), []) if tname else transcripts
        found = [(t, s) for t in candidates if (s := find_span(t.body, text, normalized))]
        if len(found) == 1:
            transcript, span = found[0]
        elif tname and not candidates:
            why = f"no interview called “{tname}” in this project"
        elif not candidates:
            why = "there are no interviews in this project yet"
        elif not found:
            why = (f"quote not found in “{tname}”" if tname else "quote not found in any interview")
        else:
            why = f"quote found in {_plural(len(found), 'interview')}, so it's unclear which one"

        if dup is not None:
            dup.added_anyway = allow_duplicates
            report.duplicates.append(dup)
            if not allow_duplicates:
                report.skipped_duplicates += 1
                continue
            if ref in existing_refs or ref in file_refs and file_refs[ref] != n:
                ref = f"{ref}#copy-{uuid.uuid4().hex[:8]}"  # a deliberate copy keeps its own reference

        note_parts = []
        title = col(row, "title")
        if title and title != text:
            note_parts.append(title)
        if col(row, "note"):
            note_parts.append(col(row, "note"))
        if transcript is None and tname:
            note_parts.append(f"Source: {tname}")
        if col(row, "participant"):
            note_parts.append(f"Participant: {col(row, 'participant')}")
        if col(row, "url"):
            note_parts.append(f"Dovetail: {col(row, 'url')}")

        h = Highlight(project_id=project.id, text=text if span is None else transcript.body[span[0]:span[1]],
                      note="\n".join(note_parts) or None, source=SOURCE, source_ref=ref,
                      import_batch_id=batch.id if batch is not None else None,
                      tags=[tags.get(name) for name in split_tags(col(row, "tags"))])
        csv_start, csv_end = _time(col(row, "start")), _time(col(row, "end"))
        if transcript is not None:
            h.transcript_id = transcript.id
            h.start_offset, h.end_offset = span
            h.start_ms = safe_ms(ms_at_offset(transcript.segments, span[0]))
            if h.start_ms is None:
                h.start_ms = csv_start
            h.end_ms = csv_end if csv_end is not None and h.start_ms == csv_start else None
            report.linked_to_transcript += 1
            if src is not None:
                src.placed += 1
                src.transcript_id, src.transcript_title = transcript.id, transcript.title
                src.chosen = _norm_title(tname) in chosen
        else:
            h.start_ms, h.end_ms = csv_start, csv_end
            report.unlinked += 1
            report.unmatched.append(ImportUnmatched(row=n, source=tname or None, reason=why or "not placed"))
        if h.start_ms is not None:
            report.times_kept += 1
        db.add(h)
        report.created += 1

    report.sources = list(sources.values())
    report.tags_created = tags.created
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return report

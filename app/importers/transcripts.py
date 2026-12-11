"""Turn an uploaded file or pasted text into (body, segments).

Formats: WebVTT, SRT, DOCX and plain text, including the speaker/timestamp
layouts that Otter, Fathom, Google Meet, Zoom and Granola use in their .txt and
.docx exports ("Name  0:03" headers, "[00:01:02] Name: text" lines, or plain
"Name: text" turns). Anything we cannot structure is kept as plain text.
"""
import io
import re
from dataclasses import dataclass

from app.importers.common import cues_to_body, merge_same_speaker, time_to_ms
from app.importers.vtt import looks_like_srt, parse_srt, parse_vtt

SUPPORTED_EXTENSIONS = (".vtt", ".srt", ".txt", ".md", ".docx")


class TranscriptFormatError(ValueError):
    pass


@dataclass
class ParsedTranscript:
    body: str
    segments: list[dict] | None
    fmt: str  # vtt | srt | docx | text | text+speakers


_T = r"\d{1,2}:\d{2}(?::\d{2})?"
_BARE_TIME = re.compile(rf"^[\(\[]?({_T})[\)\]]?$")
# "[00:01:02] Priya: text", "00:01 - Priya: text"
_INLINE = re.compile(rf"^[\(\[]?({_T})[\)\]]?\s*(?:[-–—|]\s*)?([^:\n]{{1,40}}?):\s+(.+)$")
# "Priya Shah  0:03" (Otter), "Priya (00:01:02)"
_HDR_NAME_TIME = re.compile(rf"^([^\d\s\[\(][^\t:]{{0,40}}?)\s+[\(\[]?({_T})[\)\]]?$")
# "0:03 - Priya" (Fathom), "[00:01:02] Priya"
_HDR_TIME_NAME = re.compile(rf"^[\(\[]?({_T})[\)\]]?\s*(?:[-–—|]\s*)?([^\d\s:][^:]{{0,40}}?)$")
_NAME_COLON = re.compile(r"^([^\d\s:][^:\n]{0,40}?):\s+(.+)$")


def _ok_name(name: str) -> bool:
    name = name.strip()
    return bool(name) and len(name.split()) <= 5 and not name.endswith((".", "?", "!", ",")) \
        and not name.lower().startswith(("http", "www"))


def parse_plain(text: str) -> ParsedTranscript:
    lines = [ln.strip() for ln in text.split("\n")]
    content = [ln for ln in lines if ln]
    cues: list[dict] = []
    current: dict | None = None
    pending_ms: int | None = None
    orphans = 0

    def flush():
        nonlocal current
        if current and current["lines"]:
            cues.append({"start_ms": current["start_ms"], "end_ms": None, "speaker": current["speaker"],
                         "text": " ".join(current["lines"])})
        current = None

    for ln in content:
        if m := _BARE_TIME.match(ln):
            flush()
            pending_ms = time_to_ms(m.group(1))
        elif (m := _INLINE.match(ln)) and _ok_name(m.group(2)):
            flush()
            cues.append({"start_ms": time_to_ms(m.group(1)), "end_ms": None, "speaker": m.group(2).strip(), "text": m.group(3).strip()})
        elif (m := _HDR_NAME_TIME.match(ln)) and _ok_name(m.group(1)):
            flush()
            current = {"start_ms": time_to_ms(m.group(2)), "speaker": m.group(1).strip(), "lines": []}
        elif (m := _HDR_TIME_NAME.match(ln)) and _ok_name(m.group(2)):
            flush()
            current = {"start_ms": time_to_ms(m.group(1)), "speaker": m.group(2).strip(), "lines": []}
        elif current is not None:
            current["lines"].append(ln)
        elif (m := _NAME_COLON.match(ln)) and _ok_name(m.group(1)) and len(m.group(1).split()) <= 4:
            cues.append({"start_ms": pending_ms, "end_ms": None, "speaker": m.group(1).strip(), "text": m.group(2).strip()})
            pending_ms = None
        elif cues and cues[-1].get("speaker"):
            # A wrapped continuation of the previous turn.
            cues[-1]["text"] += " " + ln
            orphans += 1
        else:
            # Text before the first turn (a title, a date). Keep it as its own line.
            cues.append({"start_ms": None, "end_ms": None, "speaker": None, "text": ln})
            orphans += 1
    flush()

    speakers = {c["speaker"] for c in cues if c.get("speaker")}
    if sum(1 for c in cues if c.get("speaker")) >= 2 and speakers and orphans <= 0.3 * max(len(content), 1):
        for a, b in zip(cues, cues[1:]):
            if a["end_ms"] is None and b["start_ms"] is not None:
                a["end_ms"] = b["start_ms"]
        body, segments = cues_to_body(cues)
        return ParsedTranscript(body, segments, "text+speakers")
    return ParsedTranscript(text.strip(), None, "text")


def parse_text(text: str) -> ParsedTranscript:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    if text.lstrip().startswith("WEBVTT"):
        body, segments = parse_vtt(text, merge=True)
        return ParsedTranscript(body, segments, "vtt")
    if looks_like_srt(text):
        body, segments = parse_srt(text, merge=True)
        return ParsedTranscript(body, segments, "srt")
    return parse_plain(text)


def decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise TranscriptFormatError("the file is not UTF-8 text; save it as UTF-8 and try again")


def docx_to_text(data: bytes) -> str:
    try:
        from docx import Document
    except ImportError:  # pragma: no cover - dependency is in pyproject
        raise TranscriptFormatError(".docx support needs the python-docx package")
    try:
        doc = Document(io.BytesIO(data))
    except Exception:
        raise TranscriptFormatError("could not read this .docx file")
    lines = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append("  ".join(dict.fromkeys(cells)))  # merged cells repeat their text
    return "\n".join(lines)


def parse_file(filename: str, data: bytes) -> ParsedTranscript:
    name = (filename or "").lower()
    if name.endswith(".docx"):
        parsed = parse_text(docx_to_text(data))
        if parsed.fmt == "text":
            parsed.fmt = "docx"
    elif name.endswith((".doc", ".pdf", ".rtf", ".pages")):
        raise TranscriptFormatError(f"{name.rsplit('.', 1)[-1]} files are not supported; save as .docx, .txt, .vtt or .srt")
    elif name.endswith(SUPPORTED_EXTENSIONS) or "." not in name:
        parsed = parse_text(decode(data))
    else:
        raise TranscriptFormatError("supported formats: " + ", ".join(SUPPORTED_EXTENSIONS))
    if not parsed.body.strip():
        raise TranscriptFormatError("the transcript is empty")
    return parsed

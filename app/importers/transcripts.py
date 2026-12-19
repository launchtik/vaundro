"""Turn an uploaded file or pasted text into (body, segments).

Formats: WebVTT, SRT, DOCX, JSON, CSV and plain text or Markdown, including the
speaker/timestamp layouts that Otter, Fathom, Google Meet, Zoom, Teams, tl;dv,
Grain, Fireflies and Granola use ("Name  0:03" headers, "[00:01:02] Name: text"
lines, "**Name** (00:01:02): text" in Markdown, plain "Name: text" turns, the
Teams copy-and-paste layout). Anything we cannot structure is kept as plain text.

Where the file carries them, the meeting's title and date come back too, so an
upload is named and dated without retyping.
"""
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date

from app.importers import structured
from app.importers.common import clean_text, cues_to_body, decode_text, is_notice, time_to_ms
from app.importers.vtt import looks_like_cues, looks_like_srt, parse_srt, parse_vtt

SUPPORTED_EXTENSIONS = (".vtt", ".srt", ".txt", ".md", ".docx", ".json", ".csv")


class TranscriptFormatError(ValueError):
    pass


@dataclass
class ParsedTranscript:
    body: str
    segments: list[dict] | None
    fmt: str  # vtt | srt | docx | json | csv | text | text+speakers
    title: str | None = None  # the meeting's own title, when the file has one
    interview_date: date | None = None


_T = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
_CLOCK = rf"[\[(]?({_T})[\])]?"
_BARE_TIME = re.compile(rf"^{_CLOCK}$")
# "[00:01:02] Priya: text", "00:01 - Priya: text"
_AFTER_CLOCK = r"(?:\s*[-–—|]\s*|\s+|(?<=[)\]]))"
_INLINE = re.compile(rf"^{_CLOCK}{_AFTER_CLOCK}([^:\n]{{1,40}}?):\s+(.+)$")
# "Priya Shah  0:03" (Otter), "Priya (00:01:02)", "Priya: 00:01:02"
_NAME = r"([^\d\s\[(][^:\n]{0,40}?)"
_BEFORE_CLOCK = r"(?:\s*:\s+|\s+)"
_HDR_NAME_TIME = re.compile(rf"^{_NAME}{_BEFORE_CLOCK}{_CLOCK}$")
# "0:03 - Priya" (Fathom), "[00:01:02] Priya"
_HDR_TIME_NAME = re.compile(rf"^{_CLOCK}{_AFTER_CLOCK}{_NAME}:?$")
_NAME_COLON = re.compile(r"^([^\d\s:][^:\n]{0,40}?):\s+(.+)$")
# "Priya (00:01:02): text", "Priya 0:03 - text" (Markdown exports, once the bold is gone)
_NAME_TIME_INLINE = re.compile(rf"^{_NAME}{_BEFORE_CLOCK}{_CLOCK}\s*[:\-–—|]\s+(.+)$")
# "Priya: [00:01:02.500] text"
_NAME_COLON_TIME_INLINE = re.compile(rf"^{_NAME}:\s+{_CLOCK}\s+(.+)$")
# Header lines that describe the call rather than someone speaking.
_META_NAMES = {"title", "meeting", "meeting title", "date", "time", "when", "duration", "length", "recorded",
               "recorded on", "participants", "attendees", "speakers", "link", "url", "recording", "source",
               "location", "organizer", "organiser", "host", "created", "created at", "language"}
_SECTION = re.compile(r"^(?:full\s+)?transcript:?$", re.I)


def _ok_name(name: str) -> bool:
    name = name.strip()
    return bool(name) and len(name.split()) <= 5 and not name.endswith((".", "?", "!", ",")) \
        and not name.lower().startswith(("http", "www"))


def parse_plain(text: str, *, transcript_section: bool = False) -> ParsedTranscript:
    lines = [ln.strip() for ln in text.split("\n")]
    content = [ln for ln in lines if ln]
    cues: list[dict] = []
    current: dict | None = None
    pending_ms: int | None = None
    orphans = 0  # unlabelled lines after the first turn
    header = 0  # unlabelled lines before it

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
        elif (m := _INLINE.match(ln)) and _ok_name(m[2]):
            flush()
            pending_ms = None
            cues.append({"start_ms": time_to_ms(m[1]), "end_ms": None, "speaker": m[2].strip(), "text": m[3]})
        elif (m := _NAME_TIME_INLINE.match(ln) or _NAME_COLON_TIME_INLINE.match(ln)) and _ok_name(m[1]) \
                and m[1].strip().lower() not in _META_NAMES:
            flush()
            pending_ms = None
            cues.append({"start_ms": time_to_ms(m[2]), "end_ms": None, "speaker": m[1].strip(), "text": m[3]})
        elif (m := _HDR_NAME_TIME.match(ln)) and _ok_name(m[1]) \
                and m[1].strip().lower() not in _META_NAMES:
            flush()
            pending_ms = None
            current = {"start_ms": time_to_ms(m[2]), "speaker": m[1].strip(), "lines": []}
        elif (m := _HDR_TIME_NAME.match(ln)) and _ok_name(m[2]):
            flush()
            pending_ms = None
            current = {"start_ms": time_to_ms(m[1]), "speaker": m[2].strip(), "lines": []}
        elif current is not None:
            current["lines"].append(ln)
        elif (m := _NAME_COLON.match(ln)) and not any(c.get("speaker") for c in cues) \
                and m.group(1).strip().lower() in _META_NAMES:
            # "Date: 2 Dec 2026" above the first turn is about the call, not a speaker.
            cues.append({"start_ms": None, "end_ms": None, "speaker": None, "text": ln})
            header += 1
        elif (m := _NAME_COLON.match(ln)) and _ok_name(m[1]) and len(m[1].split()) <= 4:
            cues.append({"start_ms": pending_ms, "end_ms": None, "speaker": m.group(1).strip(), "text": m.group(2).strip()})
            pending_ms = None
        elif cues and cues[-1].get("speaker"):
            # A wrapped continuation of the previous turn.
            cues[-1]["text"] += " " + ln
            orphans += 1
        else:
            # Text before the first turn (a title, a date). Keep it as its own line.
            cues.append({"start_ms": None, "end_ms": None, "speaker": None, "text": ln})
            if any(c.get("speaker") for c in cues):
                orphans += 1
            else:
                header += 1
    flush()

    # Exports open with a few header lines (title, date, length); prose has many lines and few "Name:" turns.
    turns = sum(1 for c in cues if c.get("speaker"))
    timed = any(c["speaker"] and c["start_ms"] is not None for c in cues)
    enough_turns = turns >= 2 or (transcript_section and timed)
    if header <= 12 and enough_turns and (timed or orphans <= 0.3 * max(len(content) - header, 1)):
        for a, b in zip(cues, cues[1:]):
            if a["start_ms"] is not None and b["start_ms"] is not None and a["start_ms"] <= b["start_ms"]:
                a["end_ms"] = b["start_ms"]
        body, segments = cues_to_body(cues)
        return ParsedTranscript(body, segments, "text+speakers")
    return ParsedTranscript(text.strip(), None, "text")


_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),
    (re.compile(rf"\b({_MONTHS})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I),
     lambda m: (int(m[3]), _month(m[1]), int(m[2]))),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTHS})[a-z]*\.?,?\s+(\d{{4}})\b", re.I),
     lambda m: (int(m[3]), _month(m[2]), int(m[1]))),
]


def _month(name: str) -> int:
    return ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(name[:3].lower()) + 1


def find_date(text: str) -> date | None:
    for rx, parts in _DATE_PATTERNS:
        if m := rx.search(text):
            try:
                return date(*parts(m))
            except ValueError:
                continue
    return None


# Markdown, so "**Ana Lima** (00:01:02): text" and "- **Date:** 2 Dec" read like plain text.
_MD_PREFIX = re.compile(r"^(?:#{1,6}\s+|>\s?|(?:[-*+]|\d{1,3}\.)\s+)+")
_MD_LINK = re.compile(r"\[([^\[\]]*)\]\([^()]*\)")
_MD_EMPHASIS = re.compile(r"(\*\*|__)(.+?)\1|(?<![\w*])[*_](?![\s*_])([^*_\n]+?)(?<!\s)[*_](?![\w*])")
_FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)


def _clean_md(line: str) -> str:
    line = _MD_PREFIX.sub("", line.strip())
    line = _MD_LINK.sub(r"\1", line)
    line = _MD_EMPHASIS.sub(lambda m: m.group(2) or m.group(3), line)
    return line.strip()


# Teams "copy transcript": a name, "0 minutes 29 seconds0:29", "Name 0 minutes 29 seconds", what they said,
# then the next speaker's initials. We turn each turn into an Otter-style "Name  0:29" header.
_TEAMS_SPOKEN_TIME = re.compile(
    r"^(?=.*(?:hours?|minutes?|seconds?))(?:\d+ hours? ?)?(?:\d+ minutes? ?)?(?:\d+ seconds?)?\s*(\d{1,2}:\d{2}(?::\d{2})?)$")
_TEAMS_SPOKEN_HEADER = re.compile(r"(?<!\d)\d+ (?:hours?|minutes?|seconds?)$")


def _teams_copy_paste(lines: list[str]) -> list[str]:
    hits = [i for i, ln in enumerate(lines) if i > 0 and _TEAMS_SPOKEN_TIME.match(ln)]
    if len(hits) < 2:
        return lines
    drop: set[int] = set()
    replace: dict[int, str] = {}
    for i in hits:
        name = lines[i - 1]
        drop.add(i - 1)
        replace[i] = f"{name}  {_TEAMS_SPOKEN_TIME.match(lines[i]).group(1)}"
        if i + 1 < len(lines) and lines[i + 1].startswith(name) and _TEAMS_SPOKEN_HEADER.search(lines[i + 1]):
            drop.add(i + 1)
        if i >= 2 and re.fullmatch(r"[A-Z]{1,3}", lines[i - 2]):
            drop.add(i - 2)  # avatar initials
    return [replace.get(i, ln) for i, ln in enumerate(lines) if i not in drop]


def _meta_from(lines: list[str], heading: str | None = None) -> tuple[str | None, date | None]:
    """Title and date from header lines ("Title: ...", "Date: ...", a "# Heading", "Weekly sync - Transcript").
    A plain first line is not taken as the title: it is too often a sentence."""
    title = when = None
    for ln in lines:
        key, sep, value = ln.partition(":")
        key = key.strip().lower()
        if sep and key in ("title", "meeting", "meeting title") and value.strip() and not title:
            title = value.strip()
        elif sep and key in ("date", "when", "recorded", "recorded on", "created", "created at") and not when:
            when = find_date(value)
    if not title and heading:
        title = heading
    if not title and lines:
        named = re.sub(r"(?<!\s)\s*[-–—|]\s*transcript$", "", lines[0], flags=re.I).strip()  # "Weekly sync - Transcript"
        if named != lines[0]:
            cut = named.rfind("(")  # drop "(2026-12-01 10:00 GMT)"; no regex: two open runs around \d{4} are quadratic
            if named.endswith(")") and cut >= 0 and re.search(r"\d{4}", named[cut:]):
                named = named[:cut]
            title = named.strip() or None
    if not when:
        when = next((d for d in (find_date(ln) for ln in lines[:6]) if d), None)
    return (title[:300] if title else None), when


def _parse_prose(text: str) -> ParsedTranscript:
    """Plain text or Markdown, with an optional header (front matter, title, date, attendees) above a
    "Transcript" heading."""
    title = when = None
    if fm := _FRONT_MATTER.match(text):
        title, when = _meta_from([ln.strip() for ln in fm.group(1).split("\n") if ln.strip()])
        text = text[fm.end():]
    heading = next((_clean_md(ln) for ln in text.split("\n") if re.match(r"#\s+\S", ln.strip())), None)
    lines = [_clean_md(ln) for ln in text.split("\n")]
    lines = [ln for ln in lines if ln and not is_notice(ln) and not re.fullmatch(r"[-*_=]{3,}", ln)]
    lines = _teams_copy_paste(lines)
    section = next((i for i, ln in enumerate(lines) if _SECTION.match(ln)), None)
    if section is not None and section + 1 < len(lines):
        parsed = parse_plain("\n".join(lines[section + 1:]), transcript_section=True)
        if parsed.fmt == "text+speakers":
            t, d = _meta_from(lines[:section], heading if heading in lines[:section] else None)
            parsed.title, parsed.interview_date = title or t, when or d
            return parsed
    parsed = parse_plain("\n".join(lines))
    if parsed.fmt != "text+speakers":
        return ParsedTranscript(text.strip(), None, "text", title, when)
    first_turn = next((s["offset"] for s in parsed.segments if s.get("speaker")), 0)
    header = parsed.body[:first_turn].split("\n") if first_turn else []
    t, d = _meta_from([ln for ln in header if ln.strip()], heading if heading in header else None)
    parsed.title, parsed.interview_date = title or (t if header else None), when or d
    return parsed


def parse_text(text: str, cue_file: bool = False) -> ParsedTranscript:
    """cue_file: the file is named .vtt or .srt, so a single cue time line is enough to read it as cues."""
    text = clean_text(text).replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    if text.lstrip().startswith("WEBVTT"):
        body, segments = parse_vtt(text, merge=True)
        return ParsedTranscript(body, segments, "vtt")
    if looks_like_srt(text):
        body, segments = parse_srt(text, merge=True)
        return ParsedTranscript(body, segments, "srt")
    if looks_like_cues(text, 1 if cue_file else 2):  # Teams/Stream: "0:0:0.0 --> 0:0:5.270", often inside a .docx
        body, segments = parse_vtt(text, merge=True)
        if body.strip():
            return ParsedTranscript(body, segments, "vtt")
    return _parse_prose(text)


def parse_structured(kind: str, raw: str) -> ParsedTranscript:
    try:
        out = structured.parse_json(raw) if kind == "json" else structured.parse_csv(raw)
    except structured.StructuredFormatError as e:
        raise TranscriptFormatError(str(e))
    body, segments = structured.to_body(out["cues"])
    return ParsedTranscript(body, segments, kind, out["title"], out["date"])


def decode(data: bytes) -> str:
    try:
        return decode_text(data)
    except UnicodeDecodeError:
        raise TranscriptFormatError("the file is not UTF-8 text; save it as UTF-8 and try again")


DOCX_MAX_UNPACKED = 50 * 1024 * 1024  # a .docx is a zip: a few MB can unpack to gigabytes and fill the memory


def docx_to_text(data: bytes) -> str:
    try:
        from docx import Document
    except ImportError:  # pragma: no cover - dependency is in pyproject
        raise TranscriptFormatError(".docx support needs the python-docx package")
    try:
        unpacked = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(data)).infolist())
    except Exception:
        raise TranscriptFormatError("could not read this .docx file")
    if unpacked > DOCX_MAX_UNPACKED:  # zipfile never unpacks more than these sizes, so they can be trusted
        raise TranscriptFormatError("this .docx file is too large once unpacked")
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
        raise TranscriptFormatError(f"{name.rsplit('.', 1)[-1]} files are not supported; save as .docx, .txt, .vtt, .srt, .json or .csv")
    elif name.endswith((".json", ".csv")):
        parsed = parse_structured(name.rsplit(".", 1)[-1], decode(data).replace("\r\n", "\n"))
    elif name.endswith(SUPPORTED_EXTENSIONS) or "." not in name:
        parsed = parse_text(decode(data), cue_file=name.endswith((".vtt", ".srt")))
    else:
        raise TranscriptFormatError("supported formats: " + ", ".join(SUPPORTED_EXTENSIONS))
    if not parsed.body.strip():
        raise TranscriptFormatError("the transcript is empty")
    return parsed

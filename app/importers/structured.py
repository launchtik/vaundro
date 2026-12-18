"""Transcripts exported as data, including Fireflies CSV or JSON and saved Fathom JSON."""
import csv
import io
import json
import math
import re
from datetime import date, datetime, timezone

from app.importers.common import clean_text, cues_to_body, is_notice, merge_same_speaker, time_to_ms

# field -> accepted names (compared after lower-casing and dropping spaces, _ and -).
JSON_KEYS = {
    "speaker": ["speakername", "speaker", "name", "speakerlabel", "participant", "person"],
    "text": ["text", "sentence", "content", "rawtext", "transcript", "words", "utterance"],
    "start": ["starttime", "start", "startms", "startseconds", "timestamp", "time", "offset", "begin"],
    "end": ["endtime", "end", "endms", "endseconds", "stop"],
}
CSV_HEADERS = {
    "speaker": JSON_KEYS["speaker"] + ["speakers", "speakerlabels", "who"],
    "text": JSON_KEYS["text"] + ["sentences", "said", "message"],
    "start": JSON_KEYS["start"] + ["startat", "from"],
    "end": JSON_KEYS["end"] + ["endat", "to"],
}
# Lists of turns, in the order we look for them.
_LIST_KEYS = ["sentences", "utterances", "segments", "transcript", "entries", "items", "monologues", "results"]
_TITLE_KEYS = ["title", "meetingtitle", "name", "topic", "subject"]
_DATE_KEYS = ["date", "datestring", "starttime", "startedat", "createdat", "meetingdate", "recordedat"]


class StructuredFormatError(ValueError):
    pass


def _norm(key: str) -> str:
    return re.sub(r"[\s_\-.]", "", str(key)).lower()


def _pick(obj: dict, names: list[str]):
    by_norm = {_norm(k): k for k in obj}
    for name in names:
        if name in by_norm and obj[by_norm[name]] not in (None, ""):
            return by_norm[name], obj[by_norm[name]]
    return None, None


def _time(key: str | None, value, seconds: bool) -> tuple[int | None, bool]:
    """Milliseconds and whether a numeric value without a declared unit might have been in ms."""
    if isinstance(value, str) and ":" in value:
        return time_to_ms(value.strip().strip("[]()")), False
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None, False
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None, False
    if not math.isfinite(number) or abs(number) > 10**12:
        return None, False
    field = _norm(key or "")
    if field.endswith("ms"):
        return int(number), False
    return round(number * 1000), not seconds and not field.endswith("seconds")


def _speaker_text(value) -> str | None:
    if isinstance(value, dict):  # {"name": "Ana", "id": 3}
        _, value = _pick(value, ["name", "displayname", "speakername", "label"])
    if value is None or isinstance(value, (list, dict)):
        return None
    s = clean_text(str(value)).strip()  # JSON escapes can carry NUL and lone surrogates
    return s[:120] or None


def _turn_text(value) -> str:
    if isinstance(value, list):  # word lists: [{"word": "Hi"}, ...] or ["Hi", "there"]
        parts = []
        for w in value:
            if isinstance(w, dict):
                _, w = _pick(w, ["word", "text", "value"])
            if w is not None:
                parts.append(str(w))
        value = " ".join(parts)
    return re.sub(r"\s+", " ", clean_text(str(value or ""))).strip()


def _speaker_names(holder: dict) -> dict[str, str]:
    """Fireflies includes a speaker directory alongside the sentences."""
    _, speakers = _pick(holder, ["speakers"])
    if not isinstance(speakers, list):
        return {}
    names = {}
    for speaker in speakers:
        if isinstance(speaker, dict) and (name := _speaker_text(speaker)):
            _, speaker_id = _pick(speaker, ["id", "speakerid"])
            if isinstance(speaker_id, (int, str)):
                names[str(speaker_id)] = name
    return names


def _turns(rows: list[dict], keys: dict[str, list[str]], holder: dict | None = None) -> list[dict]:
    cues = []
    ambiguous = []
    names = _speaker_names(holder) if holder else {}
    sentences = holder is not None and _pick(holder, ["sentences"])[1] is rows
    for row in rows:
        if not isinstance(row, dict):
            continue
        _, text = _pick(row, keys["text"])
        text = _turn_text(text)
        if not text or is_notice(text):
            continue
        _, speaker = _pick(row, keys["speaker"])
        speaker = _speaker_text(speaker)
        if speaker is None and names:
            _, speaker_id = _pick(row, ["speakerid"])
            speaker = names.get(str(speaker_id))
        sk, start = _pick(row, keys["start"])
        ek, end = _pick(row, keys["end"])
        # The Fireflies sentence schema declares numeric start_time and end_time in seconds.
        fireflies = sentences and ("speaker_name" in row or "speaker_id" in row)
        start_ms, guess_start = _time(sk, start, fireflies and sk == "start_time")
        end_ms, guess_end = _time(ek, end, fireflies and ek == "end_time")
        cue = {"start_ms": start_ms, "end_ms": end_ms, "speaker": speaker, "text": text}
        cues.append(cue)
        if guess_start:
            ambiguous.append((cue, "start_ms"))
        if guess_end:
            ambiguous.append((cue, "end_ms"))
    # Keep the existing guess for unitless numbers. Clock strings and explicitly named units
    # must keep their own interpretation even in a file that also has unitless numbers.
    if any(key == "start_ms" and cue[key] > 86_400_000 for cue, key in ambiguous):
        for cue, key in ambiguous:
            cue[key] //= 1000
    return cues


def _date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = value / 1000 if value > 10_000_000_000 else value  # Fireflies' API gives milliseconds
        try:
            return datetime.fromtimestamp(secs, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
    s = str(value).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    return None


def _find_turn_list(doc) -> tuple[list, dict]:
    """Return (turns, the object that holds them). Looks one or two levels down, for API wrappers
    like {"data": {"transcript": {...}}}."""
    if isinstance(doc, list):
        return doc, {}
    if not isinstance(doc, dict):
        return [], {}
    queue = [doc]
    for _ in range(3):
        nxt = []
        for obj in queue:
            for key in _LIST_KEYS:
                k, v = _pick(obj, [key])
                if isinstance(v, list) and any(isinstance(x, dict) for x in v):
                    return v, obj
            nxt += [v for v in obj.values() if isinstance(v, dict)]
        queue = nxt
    return [], {}


def parse_json(raw: str) -> dict:
    """-> {"cues", "title", "date"}; raises StructuredFormatError when no turns are found."""
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as e:
        raise StructuredFormatError(f"this is not valid JSON (line {e.lineno})")
    except RecursionError:
        raise StructuredFormatError("this JSON is nested too deeply to be a transcript")
    except ValueError:  # e.g. a number thousands of digits long
        raise StructuredFormatError("this JSON has a value that can't be read")
    rows, holder = _find_turn_list(doc)
    cues = _turns(rows, JSON_KEYS, holder)
    if not cues:
        raise StructuredFormatError("no transcript found in this JSON; expected a list of sentences with speaker and text")
    _, title = _pick(holder, _TITLE_KEYS)
    _, when = _pick(holder, _DATE_KEYS)
    return {"cues": cues, "title": title.strip()[:300] if isinstance(title, str) and title.strip() else None,
            "date": _date(when)}


def parse_csv(raw: str) -> dict:
    try:
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        return _parse_csv(raw, dialect)
    except csv.Error:  # e.g. a cell bigger than the field limit set in common.py
        raise StructuredFormatError("this CSV could not be read; export it again as a plain UTF-8 CSV")


def _parse_csv(raw: str, dialect) -> dict:
    reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
    headers = reader.fieldnames or []
    normed = {_norm(h) for h in headers}
    if {"highlight", "highlighttext", "tags"} & normed and not ({"speaker", "speakername"} & normed):
        raise StructuredFormatError("this looks like a Dovetail highlights CSV; use Import from Dovetail instead")
    if not any(n in normed for n in CSV_HEADERS["text"]):
        raise StructuredFormatError("no text column in this CSV. Accepted names: " + ", ".join(CSV_HEADERS["text"][:6]))
    cues = _turns(list(reader), CSV_HEADERS)
    if not cues:
        raise StructuredFormatError("the CSV has no transcript rows")
    return {"cues": cues, "title": None, "date": None}


def to_body(cues: list[dict]) -> tuple[str, list[dict]]:
    cues = merge_same_speaker(cues)
    for a, b in zip(cues, cues[1:]):
        if a["end_ms"] is None and b["start_ms"] is not None:
            a["end_ms"] = b["start_ms"]
    return cues_to_body(cues)

"""Helpers shared by the transcript parsers."""
import csv
import math
import re

# Python's csv module refuses cells over 128 KB by default. One long turn can be bigger, so every reader here
# (transcript CSVs and Dovetail CSVs) gets the same, larger limit. Uploads are capped at 20 MB anyway.
csv.field_size_limit(20 * 1024 * 1024)

# Times are stored in Postgres integers (highlights.start_ms); anything outside 0 .. 2**31-1 ms (596 hours)
# is not a real time in an interview, so it is dropped rather than stored.
MAX_MS = 2**31 - 1


def safe_ms(value) -> int | None:
    """A time in milliseconds that can be stored, or None (negative, too large or not a number)."""
    if isinstance(value, float) and math.isfinite(value):
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= MAX_MS else None


def clean_text(text: str) -> str:
    """Text Postgres can store: NUL characters dropped (never meant to be in a transcript), and a lone
    surrogate (a broken "\\ud800" escape in a JSON file) replaced with "?"."""
    text = text.replace("\x00", "")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = text.encode("utf-8", "replace").decode("utf-8")
    return text


def decode_text(data: bytes) -> str:
    """Bytes of a text file -> str. UTF-8 (with or without BOM) or UTF-16 (with a BOM, or without one when
    every other byte is NUL, as Windows tools sometimes write it). NUL characters are dropped.
    Raises UnicodeDecodeError for anything else."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return clean_text(data.decode("utf-16"))
    sample = data[:4096]
    if len(sample) >= 4 and sample.count(0) >= len(sample) // 3:
        odd, even = sample[1::2].count(0), sample[0::2].count(0)
        if max(odd, even) >= len(sample) // 3:
            try:
                return clean_text(data.decode("utf-16-le" if odd > even else "utf-16-be"))
            except UnicodeDecodeError:
                pass
    return clean_text(data.decode("utf-8-sig"))

# Teams writes unpadded times such as 0:0:5.270, so minutes and seconds may be one digit.
_TIME = re.compile(r"^(?:(\d{1,6}):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$")


def time_to_ms(value: str) -> int | None:
    """'1:02', '01:02:03', '00:00:01.500', '00:00:01,500' or '0:0:1.5' -> milliseconds."""
    m = _TIME.match(value.strip())
    if not m:
        return None
    h, mnt, s, frac = m.groups()
    ms = int((frac or "0").ljust(3, "0"))
    return safe_ms(((int(h or 0) * 60 + int(mnt)) * 60 + int(s)) * 1000 + ms)


def split_speaker(text: str) -> tuple[str | None, str]:
    """'Priya: Search is the worst' -> ('Priya', 'Search is the worst'). Conservative on purpose."""
    head, sep, rest = text.partition(":")
    if not sep or not head.strip() or not rest.strip():
        return None, text
    head = head.strip()
    if len(head) > 40 or len(head.split()) > 4 or head.lower().startswith(("http", "www")) or head[0].isdigit():
        return None, text
    return head, rest.strip()


def cues_to_body(cues: list[dict]) -> tuple[str, list[dict]]:
    """One line per cue ("Speaker: text"); each segment records its character offset into the body."""
    parts: list[str] = []
    offset = 0
    out: list[dict] = []
    for cue in cues:
        line = f"{cue['speaker']}: {cue['text']}" if cue.get("speaker") else cue["text"]
        if parts:
            offset += 1  # newline separator
        out.append({"start_ms": safe_ms(cue.get("start_ms")), "end_ms": safe_ms(cue.get("end_ms")),
                    "speaker": cue.get("speaker"), "text": cue["text"], "offset": offset, "length": len(line)})
        parts.append(line)
        offset += len(line)
    return "\n".join(parts), out


def merge_same_speaker(cues: list[dict]) -> list[dict]:
    """Recorders split one turn into many short cues; join consecutive cues by the same speaker."""
    merged: list[dict] = []
    for cue in cues:
        prev = merged[-1] if merged else None
        if prev and cue.get("speaker") and prev.get("speaker") == cue.get("speaker"):
            prev["text"] = f"{prev['text']} {cue['text']}"
            prev["end_ms"] = cue.get("end_ms") or prev.get("end_ms")
        else:
            merged.append(dict(cue))
    return merged


# Lines the meeting tool adds itself, not something anyone said (Teams, Meet).
# "Jane Doe started transcription": the name is at most five words, each starting with a capital or a
# non-Latin letter (particles like "van" allowed), so a sentence that ends the same way stays speech.
_NAME_WORD = r"(?:(?![a-z])\w[^\s.?!]*|van|von|de|da|di|del|der|du|le|la|bin|al)"
_NOTICE = re.compile(rf"^(?:(?![a-z])\w[^\s.?!]*(?:\s+{_NAME_WORD}){{0,4}}\s(?:started|stopped) transcription\.?"
                     r"|AI-generated content may be incorrect\.?)$")


def is_notice(line: str) -> bool:
    return bool(_NOTICE.match(line.strip()))


def looks_like_name(text: str) -> bool:
    """A speaker name on a line of its own: short, no sentence ending, no digits."""
    text = text.strip()
    return bool(text) and len(text) <= 60 and len(text.split()) <= 5 and not any(ch.isdigit() for ch in text) \
        and not text.endswith((".", "?", "!", ",", "…", ":")) and not text.lower().startswith(("http", "www"))

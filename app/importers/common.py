"""Helpers shared by the transcript parsers."""
import re

_TIME = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?$")


def time_to_ms(value: str) -> int | None:
    """'1:02', '01:02:03', '00:00:01.500' or '00:00:01,500' -> milliseconds."""
    m = _TIME.match(value.strip())
    if not m:
        return None
    h, mnt, s, frac = m.groups()
    ms = int((frac or "0").ljust(3, "0"))
    return ((int(h or 0) * 60 + int(mnt)) * 60 + int(s)) * 1000 + ms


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
        out.append({"start_ms": cue.get("start_ms"), "end_ms": cue.get("end_ms"), "speaker": cue.get("speaker"),
                    "text": cue["text"], "offset": offset, "length": len(line)})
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

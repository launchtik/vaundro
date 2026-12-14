"""Find a quote inside a transcript body, tolerant of whitespace, case and curly quotes."""
import re

_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                        "…": "...", " ": " "})
_WS = re.compile(r"\s+")


def _normalize_with_map(s: str) -> tuple[str, list[int]]:
    """Lowercase, unify quotes/dashes, collapse whitespace. Returns the text and, for each
    character, its index in the original string."""
    out: list[str] = []
    idx: list[int] = []
    prev_space = False
    for i, ch in enumerate(s):
        ch = ch.translate(_TRANS).lower()
        for c in ch:  # "…" expands to three characters
            if c.isspace():
                if prev_space or not out:
                    continue
                out.append(" ")
                idx.append(i)
                prev_space = True
            else:
                out.append(c)
                idx.append(i)
                prev_space = False
    while out and out[-1] == " ":
        out.pop()
        idx.pop()
    return "".join(out), idx


def find_span(body: str, quote: str) -> tuple[int, int] | None:
    """Character span [start, end) of `quote` in `body`, or None if it is not there."""
    quote = quote.strip().strip('"“”').strip()
    if not quote:
        return None
    i = body.find(quote)
    if i >= 0:
        return i, i + len(quote)
    nbody, bmap = _normalize_with_map(body)
    nquote, _ = _normalize_with_map(quote)
    j = nbody.find(nquote)
    if j < 0 or not nquote:
        return None
    start = bmap[j]
    end = bmap[j + len(nquote) - 1] + 1
    return start, end


def ms_at_offset(segments: list | None, offset: int) -> int | None:
    """Start time of the segment that contains a character offset (VTT/SRT/recorder transcripts).
    Recordings transcribed by Vaundro also time each sentence ("parts"), so a quote from the middle
    of a long turn gets the time of its own sentence."""
    for seg in segments or []:
        if seg.get("offset", 0) <= offset < seg.get("offset", 0) + seg.get("length", 0) + 1:
            rel = offset - seg.get("offset", 0) - (len(seg["speaker"]) + 2 if seg.get("speaker") else 0)
            for part in reversed(seg.get("parts") or []):
                if part.get("at", 0) <= rel and part.get("start_ms") is not None:
                    return part["start_ms"]
            return seg.get("start_ms")
    return None

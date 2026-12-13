"""Where a transcript made from a recording needs checking, as character spans of its body."""
from app.transcription.build import FLAG_TEXT, label_len


def transcription_marks(segments: list | None) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]]]:
    """(unsure words, parts to check): each (start, end, reason) in body characters."""
    unsure, check = [], []
    for seg in segments or []:
        base = seg.get("offset", 0) + label_len(seg)
        for p in seg.get("parts") or []:
            a = base + p.get("at", 0)
            for s, e in p.get("low") or []:
                unsure.append((a + s, a + e, ""))
            if p.get("flags"):
                why = " ".join(FLAG_TEXT.get(f, f) for f in p["flags"])
                check.append((a, a + p.get("len", 0), why))
    return unsure, check

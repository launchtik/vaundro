"""Where a quote that an AI answer or summary cited sits in its transcript today.

The offsets were worked out when the answer was made. A transcript can be corrected afterwards, which moves the
text or changes the quoted words, so the quote itself decides where a citation points:

- "exact": still at the saved offsets.
- "moved": not at the saved offsets, but still in the transcript word for word. Corrections made in Vaundro carry
  the offsets along (app/transcription/correct.py), so this is for text changed some other way, or before that
  existed. When the words are there more than once, the occurrence nearest the saved offsets is taken and
  `copies` says how many there are, so the page can say it is a best guess.
- "changed": the cited words were corrected away (the correction marked the citation `edited`), or are no longer in
  the transcript at all. The place where they were is shown instead, marked as such. A repeated sentence that is
  still there elsewhere is never offered in their place: that would be a different moment of the interview.
- "unverified": the quote was never found in the transcript (nothing was saved to point at).
- "gone": the transcript was deleted.

A citation is named in links as `<result id>.<n>`: the n-th citation of an answer, or the n-th key point of a
summary (both counted from 1).
"""
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AIResult, Transcript
from app.textmatch import find_span, find_spans


@dataclass(frozen=True)
class Place:
    status: str
    start: int | None = None
    end: int | None = None
    copies: int = 1

    @property
    def found(self) -> bool:
        return self.start is not None


def _word_bounds(body: str, s: int, e: int) -> tuple[int, int]:
    while s > 0 and not body[s - 1].isspace():
        s -= 1
    while e < len(body) and not body[e].isspace():
        e += 1
    return s, e


def locate(body: str, quote: str, start: int | None, end: int | None, edited: bool = False) -> Place:
    if start is None or end is None or not (quote or "").strip():
        return Place("unverified")
    if 0 <= start < end <= len(body):
        span = find_span(body[start:end], quote)
        if span:
            return Place("exact", start + span[0], start + span[1])
    spans = [] if edited else find_spans(body, quote)
    if spans:
        s, e = min(spans, key=lambda sp: (abs(sp[0] - start), sp[0]))
        return Place("moved", s, e, copies=len(spans))
    s = max(0, min(start, len(body)))
    e = max(s, min(s + (end - start), len(body)))
    if s == e:  # past the end of a transcript that got shorter
        return Place("changed")
    return Place("changed", *_word_bounds(body, s, e))


def place_of(body: str, cited: dict) -> Place:
    return locate(body, cited.get("quote", ""), cited.get("start_offset"), cited.get("end_offset"),
                  bool(cited.get("edited")))


def parse_ref(raw: str) -> tuple[uuid.UUID, int] | None:
    m = re.fullmatch(r"([0-9a-fA-F-]{36})\.(\d{1,3})", raw or "")
    if not m:
        return None
    try:
        return uuid.UUID(m[1]), int(m[2])
    except ValueError:
        return None


def items(result: AIResult) -> list[tuple[int, dict]]:
    """(n, item) for every quote a result cites."""
    data = result.result or {}
    if result.kind == "answer":
        return [(int(c.get("n", i)), c) for i, c in enumerate(data.get("citations", []), 1)]
    if result.kind == "summary":
        return list(enumerate(data.get("key_points", []), 1))
    return []


def item(result: AIResult, n: int) -> dict | None:
    return next((c for k, c in items(result) if k == n), None)


def transcript_id_of(result: AIResult, cited: dict) -> str | None:
    if result.kind == "summary":
        return str(result.transcript_id) if result.transcript_id else None
    return cited.get("transcript_id")


def places(db: Session, project_id: uuid.UUID, results: list[AIResult]) -> dict[str, Place]:
    """Place of every citation in `results`, keyed "<result id>.<n>". Each transcript's text is read once."""
    wanted = {transcript_id_of(r, c) for r in results for _, c in items(r)} - {None}
    ids = []
    for x in wanted:
        try:
            ids.append(uuid.UUID(x))
        except ValueError:
            pass
    bodies = {str(i): b for i, b in db.execute(select(Transcript.id, Transcript.body)
                                                .where(Transcript.id.in_(ids), Transcript.project_id == project_id))}
    out = {}
    for r in results:
        for n, c in items(r):
            tid = transcript_id_of(r, c)
            if not c.get("verified") or tid is None:
                out[f"{r.id}.{n}"] = Place("unverified")
            elif tid not in bodies:
                out[f"{r.id}.{n}"] = Place("gone")
            else:
                out[f"{r.id}.{n}"] = place_of(bodies[tid], c)
    return out

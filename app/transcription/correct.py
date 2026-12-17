"""Correcting a transcript: change a line's words or speaker, or rename a speaker everywhere.

Works for any transcript whose body is exactly its segments' "Speaker: text" lines (recordings
transcribed here, and .vtt/.srt/recorder imports). Highlights keep pointing at the same words:
every highlight's character offsets are carried through the edit, and its quoted text is
re-read from the new body. A highlight whose words were replaced by unrelated words is not moved onto
them: it keeps its quote and loses its place, and gets it back if a later edit of the line brings the words back.
Quotes that AI answers and summaries cited are carried along the same way (`_move_citations`), so a citation keeps
pointing at the words that were cited, and one whose words were corrected away is marked `edited` (app/citations.py).
"""
from __future__ import annotations

import copy
import difflib
import re
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import textmatch
from app.importers.common import safe_ms
from app.models import AIResult, Highlight, Transcript
from app.transcription.build import label_len

MAX_LINE_CHARS = 20_000
MAX_SPEAKER_CHARS = 60


def _line(seg: dict) -> str:
    return f"{seg['speaker']}: {seg['text']}" if seg.get("speaker") else seg["text"]


def correctable(t: Transcript) -> bool:
    segs = t.segments or []
    return bool(segs) and all("text" in s for s in segs) and "\n".join(_line(s) for s in segs) == t.body


_TOKEN = re.compile(r"\w+|\s+|[^\w\s]")


def _tokens(text: str) -> tuple[list[str], list[int]]:
    """Words, spaces and single other characters (punctuation, emoji), and where each starts."""
    toks = _TOKEN.findall(text)
    starts, o = [], 0
    for tok in toks:
        starts.append(o)
        o += len(tok)
    starts.append(o)
    return toks, starts


class _Map:
    """Old character position -> new, for one piece of text that changed.

    The two texts are lined up word by word first, and letter by letter only inside the words that
    changed: a letter diff of the whole line can match a repeated word with the wrong copy, which moved
    highlights next to an edit onto other words. Words that are the same on both sides keep their places.
    Letters are lined up only where the old and new words look alike ("slides" -> "a slide deck"); between
    unrelated words a letter diff only finds stray single letters, and a highlight followed one of those
    onto words it had nothing to do with."""

    def __init__(self, old: str, new: str):
        a, ao = _tokens(old)
        b, bo = _tokens(new)
        self.ops = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            oa, ob, na, nb = ao[i1], ao[i2], bo[j1], bo[j2]
            if tag == "replace" and _alike(old[oa:ob], new[na:nb]):  # line up their letters
                self.ops += [(t, oa + x1, oa + x2, na + y1, na + y2) for t, x1, x2, y1, y2 in difflib.SequenceMatcher(
                    None, old[oa:ob], new[na:nb], autojunk=False).get_opcodes()]
            else:
                self.ops.append((tag, oa, ob, na, nb))
        self.old_len, self.new_len = len(old), len(new)

    def pos(self, i: int, side: str) -> int:
        """side 'start': a position where something begins; 'end': where it ends."""
        if i >= self.old_len:
            return self.new_len
        if i <= 0 and side == "end":
            return 0  # an end right before the words (no op starts before 0, so no loop match)
        for tag, i1, i2, j1, j2 in self.ops:
            if side == "end" and i1 < i <= i2 or side == "start" and i1 <= i < i2:
                if tag == "equal":
                    return j1 + (i - i1)
                return j1 if side == "start" else j2
        return self.new_len

    def touched(self, a: int, b: int) -> bool:
        """Did anything change inside old [a, b)?"""
        return any(tag != "equal" and i1 < b and a < max(i2, i1 + 1) for tag, i1, i2, j1, j2 in self.ops)


def _alike(a: str, b: str) -> bool:
    """Do two pieces of text read like the same words, corrected ("forty dollars" / "fourteen dollars"), rather than
    other words put in their place ("bank sync failed" / "fine")? Half their letters line up, or they share a word."""
    a, b = a.lower(), b.lower()
    if difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.5:
        return True
    words = set(re.findall(r"\w{3,}", a))
    return any(w in words for w in re.findall(r"\w{3,}", b))


def _identity(text: str) -> _Map:
    m = _Map.__new__(_Map)
    m.ops = [("equal", 0, len(text), 0, len(text))]
    m.old_len = m.new_len = len(text)
    return m


def _remap_parts(seg: dict, m: _Map, checked: bool) -> list[dict]:
    """Carry a turn's parts (times, flags, unsure words) through a change to its text. Parts whose words
    changed, or every part when the person saved the line as checked, lose their flags."""
    out = []
    for p in seg.get("parts") or []:
        a, b = p.get("at", 0), p.get("at", 0) + p.get("len", 0)
        na, nb = m.pos(a, "start"), m.pos(b, "end")
        if nb <= na:
            continue  # the part's words were all deleted
        q = dict(p, at=na, len=nb - na)
        if checked or m.touched(a, b):
            q.update(low=[], flags=[], conf=q.get("conf"), checked=True)
        else:
            q["low"] = [[m.pos(a + s, "start") - na, m.pos(a + e, "end") - na] for s, e in p.get("low") or []]
        out.append(q)
    return out


@dataclass
class Moved:
    """What a correction did to highlights whose own words changed (quotes as they now read, or as they were
    when they lost every word and were unpinned)."""
    reworded: list[str] = field(default_factory=list)
    unpinned: list[str] = field(default_factory=list)
    repinned: list[str] = field(default_factory=list)


def _rebuild(db: Session, t: Transcript, new_segments: list[dict], maps: list[_Map]) -> Moved:
    """Write new segments and body, and move every highlight of the transcript along with its words."""
    old_segments = t.segments or []
    old_starts, new_starts = [], []
    o = n = 0
    for old, new in zip(old_segments, new_segments):
        old_starts.append((o, o + label_len(old)))
        new_starts.append((n, n + label_len(new)))
        o += len(_line(old)) + 1
        n += len(_line(new)) + 1
    old_len = len(t.body)

    def move(pos: int, side: str) -> int:
        if pos >= old_len:
            return max(n - 1, 0)
        for k in range(len(old_segments) - 1, -1, -1):
            line_start, text_start = old_starts[k]
            if pos >= line_start:
                if pos < text_start:  # inside "Speaker: "
                    new_line, new_text = new_starts[k]
                    if old_segments[k].get("speaker") == new_segments[k].get("speaker"):
                        return new_line + (pos - line_start)
                    return new_line if pos == line_start else new_text
                return new_starts[k][1] + maps[k].pos(pos - text_start, side)
        return 0

    def words_changed(a: int, b: int) -> bool:
        """Did the edit change any of the words (not just a speaker name) in old body [a, b)?"""
        for k, seg in enumerate(old_segments):
            text_start = old_starts[k][1]
            lo, hi = max(a, text_start), min(b, text_start + len(seg["text"]))
            if lo < hi and maps[k].touched(lo - text_start, hi - text_start):
                return True
        return False

    body_parts, o = [], 0
    for seg in new_segments:
        if body_parts:
            o += 1
        seg["offset"], seg["length"] = o, len(_line(seg))
        body_parts.append(_line(seg))
        o += seg["length"]
    new_body = "\n".join(body_parts)

    moved = Moved()
    for h in db.scalars(select(Highlight).where(Highlight.transcript_id == t.id)):
        if h.start_offset is None or h.end_offset is None:
            continue
        s, e = move(h.start_offset, "start"), move(h.end_offset, "end")
        # a highlight that started and ended on word boundaries still does after "Friday" became "Fridays"
        if _edge(t.body, h.start_offset):
            while 0 < s < len(new_body) and new_body[s - 1].isalnum() and new_body[s].isalnum():
                s -= 1
        if _edge(t.body, h.end_offset):
            while 0 < e < len(new_body) and new_body[e - 1].isalnum() and new_body[e].isalnum():
                e += 1
        while s < e and new_body[s].isspace():  # never start or end on a space, as when it was made
            s += 1
        while e > s and new_body[e - 1].isspace():
            e -= 1
        old_text = t.body[h.start_offset:h.end_offset]
        if e > s and (not words_changed(h.start_offset, h.end_offset) or _alike(old_text, new_body[s:e])):
            h.start_offset, h.end_offset, h.text = s, e, new_body[s:e]
            if h.text != old_text:
                moved.reworded.append(h.text)
        else:  # every word of the highlight was deleted, or other words put in their place: keep the quote, unpinned
            h.start_offset = h.end_offset = None
            h.text = old_text
            moved.unpinned.append(h.text)
    _move_citations(db, t, new_body, move, words_changed)
    t.body = new_body
    t.segments = new_segments
    return moved


def _move_citations(db: Session, t: Transcript, new_body: str, move, words_changed) -> None:
    """Carry the offsets of every quote an AI answer or summary cited from this transcript through the edit. A quote
    whose words were changed keeps the place where they were and is marked `edited`, so the citation says so instead
    of pointing at the same words somewhere else in the transcript (a sentence people repeat)."""
    results = db.scalars(select(AIResult).where(AIResult.project_id == t.project_id,
                                                AIResult.kind.in_(("answer", "summary")))).all()
    for r in results:
        if r.kind == "summary" and r.transcript_id != t.id:
            continue
        data = copy.deepcopy(r.result or {})
        cited = data.get("citations" if r.kind == "answer" else "key_points") or []
        touched = False
        for c in cited:
            if r.kind == "answer" and c.get("transcript_id") != str(t.id):
                continue
            a, b = c.get("start_offset"), c.get("end_offset")
            if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a < b <= len(t.body):
                continue
            s, e = move(a, "start"), move(b, "end")
            while s < e and new_body[s].isspace():
                s += 1
            while e > s and new_body[e - 1].isspace():
                e -= 1
            still = e > s and textmatch.find_span(new_body[s:e], c.get("quote", "")) is not None
            if still or (e > s and not words_changed(a, b) and not c.get("edited")):
                c.pop("edited", None)
            else:
                c["edited"] = True
            c["start_offset"], c["end_offset"] = s, max(s, e)
            touched = True
        if touched:
            r.result = data


def _edge(body: str, i: int) -> bool:
    """Is position i between words (not inside one)?"""
    return i <= 0 or i >= len(body) or not (body[i - 1].isalnum() and body[i].isalnum())


def _lock(db: Session, t: Transcript) -> None:
    """Read the transcript again under a row lock, so two people saving lines at the same moment can't
    each rebuild the body from the same old text (one correction would be lost, and highlights moved twice)."""
    db.refresh(t, with_for_update=True)


def edit_line(db: Session, t: Transcript, index: int, text: str, speaker: str | None) -> Moved:
    """Replace one line's words and/or speaker. Saving a line marks its flagged parts as checked.
    Returns the highlights whose own words changed."""
    _lock(db, t)
    if not correctable(t):
        raise HTTPException(409, "this transcript can't be corrected line by line")
    segs = [dict(s) for s in t.segments]
    if not 0 <= index < len(segs):
        raise HTTPException(404, "line not found")
    text = " ".join(text.split())
    if not text:
        raise HTTPException(422, "a line needs some words; to remove it, delete its words in the line before or after")
    if len(text) > MAX_LINE_CHARS:
        raise HTTPException(422, "line is too long")
    speaker = " ".join((speaker or "").split())[:MAX_SPEAKER_CHARS] or None
    if speaker and ":" in speaker:
        raise HTTPException(422, "a speaker name can't contain a colon")
    old = segs[index]
    m = _Map(old["text"], text)
    maps = [_identity(s["text"]) for s in segs]
    maps[index] = m
    segs[index] = dict(old, text=text, speaker=speaker,
                       parts=_remap_parts(old, m, checked=True), edited=True)
    moved = _rebuild(db, t, segs, maps)
    _repin(db, t, segs[index], moved)
    return moved


def _repin(db: Session, t: Transcript, seg: dict, moved: Moved) -> None:
    """Point highlights that lost their place back at their words when an edited line now has them once
    (a line put back the way it was, or words moved within the line)."""
    line = t.body[seg["offset"]:seg["offset"] + seg["length"]]
    for h in db.scalars(select(Highlight).where(Highlight.transcript_id == t.id, Highlight.start_offset.is_(None))):
        span = textmatch.find_span(line, h.text or "")
        if span is None or textmatch.find_span(line[span[1]:], h.text) is not None:
            continue  # not there, or there twice: which one is meant can't be told
        s, e = seg["offset"] + span[0], seg["offset"] + span[1]
        h.start_offset, h.end_offset, h.text = s, e, t.body[s:e]
        if h.start_ms is None:
            h.start_ms = safe_ms(textmatch.ms_at_offset(t.segments, s))
        if h.text in moved.unpinned:
            moved.unpinned.remove(h.text)  # moved within the line, not lost
        else:
            moved.repinned.append(h.text)


def rename_speaker(db: Session, t: Transcript, old: str, new: str) -> int:
    """Rename a speaker on every line. Returns how many lines changed."""
    _lock(db, t)
    if not correctable(t):
        raise HTTPException(409, "this transcript can't be corrected line by line")
    new = " ".join(new.split())[:MAX_SPEAKER_CHARS]
    if not new:
        raise HTTPException(422, "give the speaker a name")
    if ":" in new:
        raise HTTPException(422, "a speaker name can't contain a colon")
    segs = [dict(s) for s in t.segments]
    count = 0
    for s in segs:
        if s.get("speaker") == old:
            s["speaker"] = new
            count += 1
    if count:
        _rebuild(db, t, segs, [_identity(s["text"]) for s in segs])
        if t.participant == old:
            t.participant = new
    return count


def speakers(t: Transcript) -> list[str]:
    return list(dict.fromkeys(s["speaker"] for s in t.segments or [] if s.get("speaker")))

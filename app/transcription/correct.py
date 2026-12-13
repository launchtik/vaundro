"""Correcting a transcript: change a line's words or speaker, or rename a speaker everywhere.

Works for any transcript whose body is exactly its segments' "Speaker: text" lines (recordings
transcribed here, and .vtt/.srt/recorder imports). Highlights keep pointing at the same words:
every highlight's character offsets are carried through the edit, and its quoted text is
re-read from the new body.
"""
from __future__ import annotations

import difflib

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Highlight, Transcript
from app.transcription.build import label_len

MAX_LINE_CHARS = 20_000
MAX_SPEAKER_CHARS = 60


def _line(seg: dict) -> str:
    return f"{seg['speaker']}: {seg['text']}" if seg.get("speaker") else seg["text"]


def correctable(t: Transcript) -> bool:
    segs = t.segments or []
    return bool(segs) and all("text" in s for s in segs) and "\n".join(_line(s) for s in segs) == t.body


class _Map:
    """Old character position -> new, for one piece of text that changed (difflib opcodes)."""

    def __init__(self, old: str, new: str):
        self.ops = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        self.old_len, self.new_len = len(old), len(new)

    def pos(self, i: int, side: str) -> int:
        """side 'start': a position where something begins; 'end': where it ends."""
        if i >= self.old_len:
            return self.new_len
        for tag, i1, i2, j1, j2 in self.ops:
            if side == "end" and i1 < i <= i2 or side == "start" and i1 <= i < i2:
                if tag == "equal":
                    return j1 + (i - i1)
                return j1 if side == "start" else j2
        return self.new_len

    def touched(self, a: int, b: int) -> bool:
        """Did anything change inside old [a, b)?"""
        return any(tag != "equal" and i1 < b and a < max(i2, i1 + 1) for tag, i1, i2, j1, j2 in self.ops)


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


def _rebuild(db: Session, t: Transcript, new_segments: list[dict], maps: list[_Map]) -> None:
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
                if pos < text_start:  # inside "Speaker: " -> the start of the words
                    return new_starts[k][1]
                return new_starts[k][1] + maps[k].pos(pos - text_start, side)
        return 0

    body_parts, o = [], 0
    for seg in new_segments:
        if body_parts:
            o += 1
        seg["offset"], seg["length"] = o, len(_line(seg))
        body_parts.append(_line(seg))
        o += seg["length"]
    new_body = "\n".join(body_parts)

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
        if e > s:
            h.start_offset, h.end_offset, h.text = s, e, new_body[s:e]
        else:  # every word of the highlight was deleted: keep the quote, unpinned
            h.start_offset = h.end_offset = None
    t.body = new_body
    t.segments = new_segments


def _edge(body: str, i: int) -> bool:
    """Is position i between words (not inside one)?"""
    return i <= 0 or i >= len(body) or not (body[i - 1].isalnum() and body[i].isalnum())


def edit_line(db: Session, t: Transcript, index: int, text: str, speaker: str | None) -> None:
    """Replace one line's words and/or speaker. Saving a line marks its flagged parts as checked."""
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
    _rebuild(db, t, segs, maps)


def rename_speaker(db: Session, t: Transcript, old: str, new: str) -> int:
    """Rename a speaker on every line. Returns how many lines changed."""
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

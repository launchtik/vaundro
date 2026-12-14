"""Turn the engine's parts into a Vaundro transcript (body + segments).

The body is the same "Speaker: text" lines every other importer writes, so highlights, tags,
search and AI work unchanged. Each line is one speaker turn. A turn keeps its pieces in
`segments[i]["parts"]`, each with its own time, and what the model was unsure of:

    {"at": 0, "len": 42, "start_ms": 1200, "end_ms": 4100,
     "conf": 0.93,              # mean word probability; None when the model gives none (Whisper)
     "low": [[10, 17]],         # words to check, character spans inside the part
     "flags": ["low_confidence"]}   # why the whole part should be checked

`at`/`len` are character positions inside the turn's text (after "Speaker: ").
"""
from __future__ import annotations

from app.importers.common import cues_to_body
from app.importers.transcripts import ParsedTranscript

# Start a new line when one speaker talks this long without a pause, so lines stay readable.
MAX_TURN_MS = 90_000
NEW_LINE_GAP_MS = 4_000

FLAG_TEXT = {
    "low_confidence": "The speech model was unsure of this part.",
    "repeated": "The same words repeat, which often means the model got stuck.",
    "too_few_words": "Fewer words than the length of speech suggests; something may be missing.",
    "too_many_words": "More words than fit this stretch of speech; some may be invented.",
}


def turns_from_parts(parts) -> list[dict]:
    """Group consecutive parts by speaker into turns (the transcript's lines)."""
    turns: list[dict] = []
    for p in parts:
        text = p.text.strip()
        if not text:
            continue
        prev = turns[-1] if turns else None
        if (prev and prev["speaker"] == p.speaker and p.start_ms - prev["end_ms"] < NEW_LINE_GAP_MS
                and p.end_ms - prev["start_ms"] <= MAX_TURN_MS):
            at = len(prev["text"]) + 1
            prev["text"] += " " + text
            prev["end_ms"] = p.end_ms
        else:
            at = 0
            prev = {"speaker": p.speaker, "start_ms": p.start_ms, "end_ms": p.end_ms, "text": text, "parts": []}
            turns.append(prev)
        lead = len(p.text) - len(p.text.lstrip())
        low = [[s - lead, e - lead] for s, e in p.low_words if 0 <= s - lead < e - lead <= len(text)]
        prev["parts"].append({"at": at, "len": len(text), "start_ms": p.start_ms, "end_ms": p.end_ms,
                              "conf": None if p.confidence is None else round(float(p.confidence), 3),
                              "low": low, "flags": list(p.flags)})
    return turns


def to_parsed(parts) -> ParsedTranscript:
    turns = turns_from_parts(parts)
    body, segments = cues_to_body(turns)
    for seg, turn in zip(segments, turns):
        seg["parts"] = turn["parts"]
    return ParsedTranscript(body, segments, "audio")


def label_len(seg: dict) -> int:
    """Characters before the turn's text on its line ("Speaker 1: ")."""
    return len(seg["speaker"]) + 2 if seg.get("speaker") else 0


def to_check(segments: list | None) -> list[dict]:
    """Parts the person should look at: [{turn, start_ms, flags, words}] in transcript order."""
    out = []
    for i, seg in enumerate(segments or []):
        for p in seg.get("parts") or []:
            if p.get("flags") or p.get("low"):
                out.append({"turn": i, "start_ms": p.get("start_ms"), "flags": p.get("flags") or [],
                            "words": len(p.get("low") or [])})
    return out

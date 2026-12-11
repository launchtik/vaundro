"""Minimal WebVTT parser (Dovetail and most meeting recorders export transcripts as .vtt).

Returns plain text for `transcripts.body` plus segments with character offsets
into that text, so highlights can later be mapped back to timestamps.
"""
import re

_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})")
_CUE_TIME = re.compile(rf"^\s*{_TIME.pattern}\s+-->\s+{_TIME.pattern}")
_VOICE = re.compile(r"^<v(?:\.[^ >]*)?\s+([^>]+)>(.*?)(?:</v>)?$")
_TAGS = re.compile(r"</?[^>]+>")


def _ms(h: str | None, m: str, s: str, ms: str) -> int:
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def parse_vtt(raw: str) -> tuple[str, list[dict]]:
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    segments: list[dict] = []
    i = 0
    while i < len(lines):
        m = _CUE_TIME.match(lines[i])
        if not m:
            i += 1
            continue
        start, end = _ms(*m.groups()[:4]), _ms(*m.groups()[4:])
        i += 1
        text_lines = []
        while i < len(lines) and lines[i].strip():
            text_lines.append(lines[i].strip())
            i += 1
        text = " ".join(text_lines)
        speaker = None
        vm = _VOICE.match(text)
        if vm:
            speaker, text = vm.group(1).strip(), vm.group(2)
        elif ":" in text[:40] and not text.startswith("http"):
            head, _, rest = text.partition(":")
            if head and len(head.split()) <= 4:
                speaker, text = head.strip(), rest.strip()
        text = _TAGS.sub("", text).strip()
        if text:
            segments.append({"start_ms": start, "end_ms": end, "speaker": speaker, "text": text})

    # One line per cue; record each line's character offset into the body.
    parts: list[str] = []
    offset = 0
    out_segments: list[dict] = []
    for seg in segments:
        line = f"{seg['speaker']}: {seg['text']}" if seg["speaker"] else seg["text"]
        if parts:
            offset += 1  # newline separator
        out_segments.append({**seg, "offset": offset, "length": len(line)})
        parts.append(line)
        offset += len(line)
    return "\n".join(parts), out_segments

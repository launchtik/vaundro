"""WebVTT and SRT parsers (Dovetail, Zoom, Teams and most recorders export one of these)."""
import re

from app.importers.common import cues_to_body, merge_same_speaker, split_speaker, time_to_ms

_TS = r"(?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3}"
_CUE_TIME = re.compile(rf"^\s*({_TS})\s+-->\s+({_TS})")
_VOICE = re.compile(r"^<v(?:\.[^ >]*)?\s+([^>]+)>(.*?)(?:</v>)?$")
_TAGS = re.compile(r"</?[^>]+>")
_SRT_BRACKET_SPEAKER = re.compile(r"^\[([^\]]{1,40})\]\s*(.+)$")


def _parse_cues(raw: str) -> list[dict]:
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues: list[dict] = []
    i = 0
    while i < len(lines):
        m = _CUE_TIME.match(lines[i])
        if not m:
            i += 1
            continue
        start, end = time_to_ms(m.group(1)), time_to_ms(m.group(2))
        i += 1
        text_lines = []
        while i < len(lines) and lines[i].strip():
            text_lines.append(lines[i].strip())
            i += 1
        text = " ".join(text_lines)
        speaker = None
        vm = _VOICE.match(text)
        bm = _SRT_BRACKET_SPEAKER.match(text)
        if vm:
            speaker, text = vm.group(1).strip(), vm.group(2)
        elif bm:
            speaker, text = bm.group(1).strip(), bm.group(2)
        else:
            speaker, text = split_speaker(_TAGS.sub("", text))
        text = _TAGS.sub("", text).strip()
        if text:
            cues.append({"start_ms": start, "end_ms": end, "speaker": speaker, "text": text})
    return cues


def parse_vtt(raw: str, merge: bool = False) -> tuple[str, list[dict]]:
    cues = _parse_cues(raw)
    return cues_to_body(merge_same_speaker(cues) if merge else cues)


def parse_srt(raw: str, merge: bool = False) -> tuple[str, list[dict]]:
    # SRT cues are "index / time line / text"; the index lines are skipped by _parse_cues.
    return parse_vtt(raw, merge=merge)


def looks_like_srt(raw: str) -> bool:
    return re.search(r"^\s*\d+\s*\n\s*\d{1,2}:\d{2}:\d{2},\d{3}\s+-->", raw, re.M) is not None

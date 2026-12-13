"""WebVTT and SRT parsers (Dovetail, Zoom, Teams and most recorders export one of these).

Also reads the cue layout of older Teams and Stream transcripts, in .vtt and in
.docx: unpadded times ("0:0:0.0 --> 0:0:5.270"), no WEBVTT header, and the
speaker's name on its own line above what they said.
"""
import re
from collections import Counter

from app.importers.common import cues_to_body, is_notice, looks_like_name, merge_same_speaker, split_speaker, time_to_ms

_TS = r"(?:\d+:)?\d{1,2}:\d{1,2}[.,]\d{1,3}"
_CUE_TIME = re.compile(rf"^\s*({_TS})\s+-->\s+({_TS})")
_VOICE = re.compile(r"^<v(?:\.[^ >]*)?\s+([^>]+)>(.*?)(?:</v>)?$")
_TAGS = re.compile(r"</?[^>]+>")
_SRT_BRACKET_SPEAKER = re.compile(r"^\[([^\]]{1,40})\]\s*(.+)$")


def _blocks(raw: str) -> list[tuple[int, int, list[str]]]:
    """(start_ms, end_ms, text lines) for each cue. A cue ends at a blank line or at the next time line,
    because .docx exports often have no blank lines between cues."""
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks = []
    i = 0
    while i < len(lines):
        m = _CUE_TIME.match(lines[i])
        if not m:
            i += 1
            continue
        i += 1
        text_lines = []
        while i < len(lines) and lines[i].strip() and not _CUE_TIME.match(lines[i]):
            if not is_notice(lines[i]):
                text_lines.append(lines[i].strip())
            i += 1
        # An SRT index or a VTT cue id sitting right above the next time line is not speech.
        if text_lines and i < len(lines) and _CUE_TIME.match(lines[i]) and re.fullmatch(r"\d+|[0-9a-f-]+/\d+-\d+", text_lines[-1]):
            text_lines.pop()
        blocks.append((time_to_ms(m.group(1)), time_to_ms(m.group(2)), text_lines))
    return blocks


def _parse_cues(raw: str) -> list[dict]:
    blocks = _blocks(raw)
    # Teams/Stream: "Jane Doe" alone on the first line of the cue. The layout counts as used once a
    # name-like first line opens two or more cues; then every name-like first line is a speaker.
    # looks_like_name rejects lines that end like sentences, so a repeated "Okay." stays speech.
    firsts = Counter(b[2][0] for b in blocks if len(b[2]) >= 2 and looks_like_name(b[2][0]) and "<v" not in b[2][0])
    name_lines = set(firsts) if any(n >= 2 for n in firsts.values()) else set()
    cues: list[dict] = []
    for start, end, text_lines in blocks:
        speaker = None
        if len(text_lines) >= 2 and text_lines[0] in name_lines:
            speaker, text_lines = text_lines[0], text_lines[1:]
        text = " ".join(text_lines)
        if speaker is None:
            vm = _VOICE.match(text)
            bm = _SRT_BRACKET_SPEAKER.match(text)
            if vm:
                speaker, text = vm.group(1).strip(), vm.group(2)
            elif bm:
                speaker, text = bm.group(1).strip(), bm.group(2)
            else:
                speaker, text = split_speaker(_TAGS.sub("", text))
        text = _TAGS.sub("", text).strip()
        if text and not is_notice(text) and not (speaker and is_notice(f"{speaker} {text}")):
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


def looks_like_cues(raw: str) -> bool:
    """Cue time lines without a WEBVTT header, as in Teams .docx transcripts."""
    return sum(1 for ln in raw.split("\n") if _CUE_TIME.match(ln)) >= 2

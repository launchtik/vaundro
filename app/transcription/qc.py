"""Quality checks for transcripts: word error rate and speaker-turn accuracy.

Plain Python, no model needed, so the scoring itself is tested in every run. The test set and
its thresholds live in tests/transcription/ (see tests/test_transcription_quality.py).
"""
from __future__ import annotations

import itertools
import re
import unicodedata

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
# British and American spellings count as the same word
_SPELLING = {"apologise": "apologize", "apologised": "apologized", "dishonoured": "dishonored",
             "colour": "color", "favour": "favor", "organisation": "organization", "realise": "realize",
             "forever": "for ever", "okay": "ok"}


def _number_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + ("" if rest == 0 else " " + _number_words(rest))
    if n < 1_000_000:
        rest = n % 1000
        return _number_words(n // 1000) + " thousand" + ("" if rest == 0 else " " + _number_words(rest))
    return str(n)


def normalize(text: str) -> list[str]:
    """Lower case, no punctuation, digits spelled out: the usual footing for comparing transcripts."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.replace("’", "'").replace("‘", "'")
    text = re.sub(r"(\d),(\d{3})", r"\1\2", text)
    text = re.sub(r"(\d+)%", r"\1 percent", text)
    text = re.sub(r"\d+", lambda m: " " + _number_words(int(m.group())) + " ", text)
    text = re.sub(r"[^\w\s']", " ", text)
    text = re.sub(r"(?<!\w)'|'(?!\w)", " ", text)
    words = []
    for w in text.split():
        words.extend(_SPELLING.get(w, w).split())
    return words


def edit_ops(ref: list[str], hyp: list[str]) -> tuple[int, int, int]:
    """(substitutions, deletions, insertions) of the cheapest alignment."""
    prev = [(j, 0, 0, j) for j in range(len(hyp) + 1)]  # (cost, sub, del, ins)
    for i in range(1, len(ref) + 1):
        cur = [(i, 0, i, 0)]
        for j in range(1, len(hyp) + 1):
            if ref[i - 1] == hyp[j - 1]:
                cur.append(prev[j - 1])
                continue
            s, d, n = prev[j - 1], prev[j], cur[j - 1]
            cur.append(min((s[0] + 1, s[1] + 1, s[2], s[3]),
                           (d[0] + 1, d[1], d[2] + 1, d[3]),
                           (n[0] + 1, n[1], n[2], n[3] + 1)))
        prev = cur
    _, s, d, n = prev[-1]
    return s, d, n


def wer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    s, d, n = edit_ops(ref, hyp)
    return (s + d + n) / len(ref)


def word_changes(reference: str, hypothesis: str, context: int = 2) -> list[str]:
    """The places where the transcript differs from the reference, as short readable lines
    ('... the pricing [page -> paid] ...'), so a failed check shows what went wrong."""
    import difflib

    ref, hyp = normalize(reference), normalize(hypothesis)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        before = " ".join(ref[max(0, i1 - context):i1])
        after = " ".join(ref[i2:i2 + context])
        out.append(f"... {before} [{' '.join(ref[i1:i2]) or '-'} -> {' '.join(hyp[j1:j2]) or '-'}] {after} ...")
    return out


def corpus_wer(pairs: list[tuple[str, str]]) -> float:
    """Errors over all reference words (long clips weigh more than short ones)."""
    errors = words = 0
    for ref, hyp in pairs:
        r = normalize(ref)
        errors += sum(edit_ops(r, normalize(hyp)))
        words += len(r)
    return errors / words if words else 0.0


def speaker_accuracy(ref_turns: list[dict], hyp_parts: list[dict]) -> float:
    """Share of reference speech time given to the right speaker, under the best one-to-one
    matching of the transcript's labels ("Speaker 1") to the real speakers.

    ref_turns: [{speaker, start, end}] in seconds; hyp_parts: [{speaker, start_ms, end_ms}]."""
    ref_spk = sorted({t["speaker"] for t in ref_turns})
    hyp_spk = sorted({p.get("speaker") or "-" for p in hyp_parts})
    overlap: dict[tuple[str, str], float] = {}
    total = sum(t["end"] - t["start"] for t in ref_turns)
    for t in ref_turns:
        for p in hyp_parts:
            a = max(t["start"], p["start_ms"] / 1000)
            b = min(t["end"], p["end_ms"] / 1000)
            if b > a:
                key = (t["speaker"], p.get("speaker") or "-")
                overlap[key] = overlap.get(key, 0.0) + (b - a)
    best = 0.0
    hyp_pad = hyp_spk + [None] * max(0, len(ref_spk) - len(hyp_spk))
    for perm in itertools.permutations(hyp_pad, len(ref_spk)):
        best = max(best, sum(overlap.get((r, h), 0.0) for r, h in zip(ref_spk, perm) if h))
    return best / total if total else 1.0

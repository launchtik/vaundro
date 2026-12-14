"""Synthetic stand-ins for a Dovetail project export: transcripts as .vtt files and a highlights CSV.

Nobody on the project has a real Dovetail export yet, so these files follow the shape Dovetail documents (one VTT
per transcript, one highlights CSV per project) with column names taken from `HEADER_ALIASES`. They exercise the
importer; they do not prove it reads a real export. See docs/dovetail-import-validation.md.

Every value is made up and generated from a fixed seed, so a run is repeatable.
"""
from __future__ import annotations

import csv
import io
import random
from dataclasses import dataclass, field

# Lines in several scripts, so the import sees accents, CJK, right-to-left text, emoji and curly quotes.
PHRASES = [
    "We tried to pause the plan but the app only let us cancel.",
    "The delivery window moved twice and nobody told us.",
    "Honestly, the price was fine; the portions weren't.",
    "I'd rather pick recipes on Sunday than get surprised on Tuesday.",
    "Support sent me the same help page back — twice.",
    "Il prodotto è buono, ma la consegna è sempre in ritardo.",
    "Le café arrivait froid, c’était décevant.",
    "가격은 괜찮았는데 배송 시간이 너무 자주 바뀌었어요.",
    "주문을 잠시 멈추고 싶었는데 해지 버튼밖에 없었어요.",
    "配送の時間がいつも変わるので困りました。",
    "التوصيل كان يتأخر كل أسبوع تقريبًا.",
    "The ice packs pile up 🧊 and I can't recycle them here.",
    "My kids loved the “build your own taco” box.",
    "Ich wollte nur eine Woche aussetzen, nicht kündigen.",
    "Größere Portionen wären schön gewesen.",
]
TAGS = ["Pausing", "Delivery window", "Price", "Portions", "Support", "Packaging", "Recipe variety",
        "Kids", "배송", "가격", "Qualité", "Lieferung"]


@dataclass
class Interview:
    name: str                 # file name without .vtt; also the CSV's "Note" column value
    participant: str
    cues: list[tuple[int, int, str, str]] = field(default_factory=list)   # start ms, end ms, speaker, text

    def vtt(self) -> bytes:
        out = ["WEBVTT", ""]
        for s, e, who, txt in self.cues:
            out += [f"{_ts(s)} --> {_ts(e)}", f"<v {who}>{txt}", ""]
        return "\n".join(out).encode()


def _ts(ms: int) -> str:
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def make_interviews(n: int, minutes: int = 45, seed: int = 7) -> list[Interview]:
    """n interviews of about `minutes` each: an interviewer and one participant taking turns."""
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        who = f"Participant {i:03d} Lindqvist-Ōkubo" if i % 5 == 0 else f"Participant {i:03d}"
        iv = Interview(name=f"Exit interview {i:03d}", participant=who)
        t = 1000
        k = 0
        while t < minutes * 60_000:
            speaker = "Interviewer" if k % 2 == 0 else who
            # Each line gets a counter so every quote is unique within the export.
            words = rnd.sample(PHRASES, rnd.randint(1, 3))
            txt = f"[{i}.{k}] " + " ".join(words)
            dur = rnd.randint(3000, 25_000)
            iv.cues.append((t, t + dur, speaker, txt))
            t += dur + rnd.randint(200, 2000)
            k += 1
        out.append(iv)
    return out


HEADERS = ["Highlight", "Title", "Tags", "Note", "Description", "Participant", "Highlight ID", "URL", "Created",
           "Sentiment", "Workspace"]   # the last two are columns Vaundro doesn't use


def make_highlights(interviews: list[Interview], per_interview: int = 20, *, orphans: int = 0,
                    seed: int = 11) -> list[dict[str, str]]:
    """CSV rows: quotes cut from the interviews' participant turns (sometimes part of a turn, sometimes with
    different whitespace or straight quotes in place of curly ones), plus `orphans` rows whose transcript was
    never exported."""
    rnd = random.Random(seed)
    rows = []
    n = 0
    for iv in interviews:
        turns = [c for c in iv.cues if c[2] != "Interviewer"]
        for c in rnd.sample(turns, min(per_interview, len(turns))):
            text = c[3]
            style = n % 4
            if style == 1:                      # first sentence only
                text = text.split(". ")[0].rstrip(".") + "." if ". " in text else text
            elif style == 2:                    # copied with doubled spaces and straight quotes
                text = text.replace(" ", "  ", 2).replace("’", "'").replace("“", '"').replace("”", '"')
            rows.append({
                "Highlight": text, "Title": f"Finding {n}" if n % 3 else "",
                "Tags": "; ".join(rnd.sample(TAGS, rnd.randint(0, 3))),
                "Note": iv.name if n % 7 else iv.name + ".vtt",   # some rows name the file, as an export might
                "Description": "Said twice in the call" if n % 11 == 0 else "",
                "Participant": iv.participant, "Highlight ID": f"hl_{n:06d}",
                "URL": f"https://dovetail.example/highlights/hl_{n:06d}" if n % 2 else "",
                "Created": "2026-11-0" + str(1 + n % 9), "Sentiment": rnd.choice(["positive", "negative", ""]),
                "Workspace": "Acme research"})
            n += 1
    for j in range(orphans):
        rows.append({"Highlight": f"A quote from an interview that wasn't exported, number {j}.",
                     "Title": "", "Tags": "Orphan", "Note": f"Missing call {j}", "Description": "",
                     "Participant": "", "Highlight ID": f"orphan_{j:05d}", "URL": "", "Created": "2026-10-01",
                     "Sentiment": "", "Workspace": "Acme research"})
        n += 1
    return rows


def to_csv(rows: list[dict[str, str]], headers: list[str] | None = None, delimiter: str = ",") -> bytes:
    headers = headers or HEADERS
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=headers, delimiter=delimiter, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")

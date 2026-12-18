"""Redacting sensitive details from an interview (master plan step 68).

A person opens an interview's Redact page, Vaundro lists what looks like personal or payment details, and nothing
changes until that person ticks what should go and confirms. This is a helper for a careful reader, not
anonymization: the patterns find common shapes of emails, phone numbers, street addresses, names and card, bank and
account numbers, they miss things (a name nobody introduced, an address said in words, a detail that identifies
someone by itself) and they flag things that are fine. The pages and docs say so, and nothing here may promise more.

What it finds (``detect``):

- email addresses; phone numbers (international form, brackets, the usual 3-3-4 shape, or seven or more digits right
  after words like "phone" or "call me"); street addresses ("12 Baker Street", with a flat, town, US state and ZIP
  when they follow) and UK postcodes; card numbers (13 to 19 digits that pass the Luhn check), IBANs (that pass their
  check digits), numbers said right after "account number", "routing number", "sort code" and the like, and
  US social security numbers;
- names: the interview's participant, its speaker labels (not "Speaker 2", "Interviewer" ...), names people give
  ("my name is ...", "I'm ...", "this is ...") and names after Mr, Ms, Dr and similar. A full name also finds its
  first and last name alone, under the same label;
- the person's own terms (plan feature "redaction_terms", Team and Business): words or phrases typed for this run;
- the workspace's rules (plan feature "redaction_rules", Business): terms an owner saved for every interview, which
  kinds are ticked to begin with, and a reminder on interviews that have something to redact. Saved rules keep
  working in previews after a plan change (gating never weakens privacy); changing them needs the plan.

Each value found becomes one line to tick, with every place it occurs. Ticked values are replaced with a label in
square brackets everywhere in the interview: "[email]", "[phone]", "[address]", "[card number]", "[bank account]",
"[account number]", "[ID number]", "[redacted]" for a term, and "[name 1]", "[name 2]" ... so readers can still tell
people apart.

Where else the words go (``apply``). Redacting only the interview would leave the same words in its copies, so in
the same transaction the ticked values are also replaced in:

- the interview's title, participant, timed lines (with their word times and flags) and highlights, which keep
  pointing at the same words (a highlight over a redacted value now covers its label);
- every saved version of the interview (version history), with the highlight places each version kept, so a restore
  can't bring the words back; the new version is marked "Sensitive details redacted";
- report quotes and decision evidence copied from this interview's highlights (and copies whose highlight was
  deleted but name this interview), in the reports and decision notes now and in their saved versions;
- AI themes, summaries and answers in the project (their citations keep pointing at the right place), questions
  across projects and evidence checks in the workspace;
- this interview's highlights waiting in the recycle bin;
- webhook messages for the workspace that are still stored.

Search indexes are generated columns of the rows above, so they follow at once. What is *not* changed, and the
page says so: text people wrote themselves (highlight notes, comments, report and decision text: the page lists
where the values appear so the person can edit them), the recording the link points to, the activity and access
logs (which keep an interview's title as it was and can't be edited by design), emails and webhook messages already
sent, and backups. Stored scheduled exports that include the interview can be deleted with the same confirmation
(owners only, since only owners manage exports).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field

from sqlalchemy import any_, select, text
from sqlalchemy.orm import Session

from app.models import AIResult, Highlight, Transcript

# --- what can be found --------------------------------------------------------------------------------------------

KINDS = {  # key -> (what people call it, label it becomes)
    "email": ("Email addresses", "[email]"),
    "phone": ("Phone numbers", "[phone]"),
    "address": ("Street addresses and postcodes", "[address]"),
    "name": ("Names", "[name]"),
    "payment": ("Card, bank, account and ID numbers", "[account number]"),
}
BUILT_IN = tuple(KINDS)
TERM_LABEL = "[redacted]"
TERMS_FEATURE = "redaction_terms"
RULES_FEATURE = "redaction_rules"
MAX_TERMS = 50
MAX_TERM_CHARS = 100
MAX_PLACES = 3  # places shown for each value on the page (all of them are redacted)
VERSION_NOTE = "Sensitive details redacted"


class RedactionError(ValueError):
    pass


@dataclass
class Finding:
    kind: str            # a KINDS key, or "term"
    value: str
    label: str
    ci: bool = False     # matched without regard to case (emails and terms)
    source: str = "found"  # found | your terms | workspace rules
    places: list[tuple[str, int, int]] = field(default_factory=list)  # (field, start, end); field title|participant|body

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.value}"

    @property
    def count(self) -> int:
        return len(self.places)


_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*\.[A-Za-z]{2,24}(?![\w-])")
_PHONE = re.compile(r"(?<![\w+])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?\d{2,4}(?:[\s.-]\d{2,5}){1,4}(?![\w])"
                    r"|(?<![\w+])\+\d{7,15}(?!\w)|(?<![\w+])\d{7,12}(?!\w)")
_PHONE_WORDS = re.compile(r"\b(?:phone|mobile|cell|call|text|reach|number|tel|whatsapp|landline|fax)\b[^\n]{0,30}$", re.I)
_DATE = re.compile(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{2,4}")
_CARD = re.compile(r"(?<![\w])\d(?:[ -]?\d){12,18}(?!\w)")
_IBAN = re.compile(r"(?<![\w])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?!\w)")
_ACCOUNT = re.compile(r"\b(?:account|acct|routing|sort[- ]code|iban|swift|bsb|member(?:ship)?|policy|customer)"
                      r"(?:\s+(?:number|no\.?|#|num))?\s*(?:is|was|:|-)?\s*(?P<num>\d[\d -]{4,22}\d)(?!\w)", re.I)
_SSN = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
_STREET_TYPES = ("Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Place|Pl|Way|Terrace|Close|"
                 "Crescent|Square|Sq|Parkway|Pkwy|Highway|Hwy|Gardens|Grove|Mews|Row|Walk|Hill")
_ADDRESS = re.compile(
    r"(?<![\w])\d{1,6}[A-Za-z]?,?\s+(?:[A-Z][\w'’.-]*\s+){1,4}(?:" + _STREET_TYPES + r")\b\.?"
    r"(?:,?\s+(?:Apt|Apartment|Suite|Unit|Flat|Floor|#)\.?\s*[\w-]+)?"
    r"(?:,\s*[A-Z][A-Za-z'’ .-]{1,30}?(?=,|\s+[A-Z]{2}\s+\d{5}|$|\s*\n|\.\s))?"
    r"(?:,?\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?)?")
_POSTCODE = re.compile(r"(?<![\w])(?:[A-Z]{1,2}\d[A-Z\d]?\s\d[A-Z]{2}|[A-Z]{2}\s\d{5}(?:-\d{4})?)(?!\w)")
_US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA "
    "RI SC SD TN TX UT VT VA WA WV WI WY DC".split())

_NAME_WORD = r"[A-Z][a-z'’-]+(?:-[A-Z][a-z'’-]+)?"
_INTRO = re.compile(r"\b(?:[Mm]y name is|[Mm]y name's|I'm|I am|[Tt]his is|[Cc]all me|[Ii]t's)\s+(?P<n>" + _NAME_WORD
                    + r"(?:\s" + _NAME_WORD + r")?)")
_HONORIFIC = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof|Professor|Sir|Dame)\.?\s+(?P<n>" + _NAME_WORD
                        + r"(?:\s" + _NAME_WORD + r")?)")
# Words that follow "I'm" or "this is" with a capital letter but aren't names, and speaker labels that aren't names.
_NOT_NAMES = frozenset("""
I Im Not So Just Really Very Sure Sorry Fine Good Great Okay Ok Yes No Yeah Well Also Still Here There This That
The A An And But Or If When Then Now Today Tomorrow Monday Tuesday Wednesday Thursday Friday Saturday Sunday
January February March April May June July August September October November December English American British
Korean Canadian Australian German French Spanish Japanese Chinese Indian Glad Happy Excited Interested Going Trying
Working Looking Calling Speaking Back Done Ready New Based In On At From With About Product Manager Head Director
Lead Senior Junior Founder Engineer Designer Researcher Talking Actually Basically Kind Pretty Quite Super What Who
Where Why How Because Thanks Thank Hello Hi Hey Right Exactly Totally Definitely Probably Maybe Interviewer
Interviewee Participant Moderator Host Customer Guest Speaker Unknown Me You Us We They He She It Agent Caller
User Respondent Researcher Facilitator Note Notes Transcript Recording Q A Question Answer Everyone Team Someone
God Dear Mom Mum Dad Sir Madam Google Apple Microsoft Amazon Slack Zoom Notion Figma Jira Excel Dovetail Vaundro
""".split())
_GENERIC_SPEAKER = re.compile(r"(?i)^(?:speaker|participant|interviewer|interviewee|moderator|host|guest|customer|"
                              r"user|respondent|facilitator|caller|agent|unknown|me|you|p|i|r|q|a)\s*[\d#]*$")

_PRIORITY = {"payment": 0, "email": 1, "phone": 2, "address": 3, "term": 4, "name": 5}


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    try:
        return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1
    except ValueError:
        return False


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _phones(body: str) -> list[tuple[int, int]]:
    out = []
    for m in _PHONE.finditer(body):
        raw = m.group(0)
        d = _digits(raw)
        if not 7 <= len(d) <= 15 or _DATE.fullmatch(raw.strip()) or re.fullmatch(r"(?:19|20)\d\d(?:[\s.-](?:19|20)\d\d)*", raw):
            continue
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", raw):
            continue
        before = body[max(0, m.start() - 40):m.start()]
        if before.rstrip().endswith(("$", "€", "£", "¥", "₩")):
            continue
        international = raw.startswith("+") or "(" in raw
        shaped = re.fullmatch(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}", raw) is not None
        plain = re.fullmatch(r"\d+", raw) is not None
        if international or shaped or (_PHONE_WORDS.search(before) and (not plain or len(d) >= 8)):
            out.append(m.span())
    return out


def _payments(body: str) -> list[tuple[int, int, str]]:
    out = []
    for m in _CARD.finditer(body):
        d = _digits(m.group(0))
        if 13 <= len(d) <= 19 and _luhn(d) and len(set(d)) > 1:
            out.append((m.start(), m.end(), "[card number]"))
    for m in _IBAN.finditer(body):
        if _iban_ok(m.group(0)):
            out.append((m.start(), m.end(), "[bank account]"))
    for m in _ACCOUNT.finditer(body):
        if len(_digits(m.group("num"))) >= 5:
            out.append((m.start("num"), m.end("num"), "[account number]"))
    for m in _SSN.finditer(body):
        if not m.group(0).startswith(("000", "666", "9")):
            out.append((m.start(), m.end(), "[ID number]"))
    return out


def _addresses(body: str) -> list[tuple[int, int]]:
    out = [m.span() for m in _ADDRESS.finditer(body)]
    for m in _POSTCODE.finditer(body):
        raw = m.group(0)
        if raw[:2] in _US_STATES and raw[2] == " " and raw[3:4].isdigit():
            pass  # "CA 94107": a state and ZIP
        elif not re.fullmatch(r"[A-Z]{1,2}\d[A-Z\d]?\s\d[A-Z]{2}", raw):
            continue
        if not any(s <= m.start() < e for s, e in out):
            out.append(m.span())
    return out


def _name_ok(name: str) -> bool:
    words = name.split()
    return bool(words) and all(w not in _NOT_NAMES and len(w) >= 2 for w in words) and len(name) <= 60


def _names(t_participant: str | None, segments: list | None, texts: list[str]) -> list[str]:
    """Names in the order they come up: participant, speaker labels, then names people give."""
    found: list[str] = []

    def add(n: str):
        n = " ".join(n.split()).strip(" .,:;")
        if n and n not in found:
            found.append(n)

    if t_participant and not _GENERIC_SPEAKER.match(t_participant.strip()):
        add(t_participant)
    for s in segments or []:
        sp = (s.get("speaker") or "").strip() if isinstance(s, dict) else ""
        if sp and not _GENERIC_SPEAKER.match(sp) and re.search(r"[A-Za-z]", sp):
            add(sp)
    for body in texts:
        for rx in (_INTRO, _HONORIFIC):
            for m in rx.finditer(body):
                n = m.group("n")
                words = n.split()
                while words and words[-1] in _NOT_NAMES:  # "I'm Jane Actually" -> Jane
                    words.pop()
                if words and _name_ok(" ".join(words)):
                    add(" ".join(words))
    return found


def parse_terms(raw: str | list[str] | None) -> list[str]:
    items = raw if isinstance(raw, list) else (raw or "").splitlines()
    out: list[str] = []
    for line in items:
        term = " ".join(str(line).split())
        if not term:
            continue
        if len(term) > MAX_TERM_CHARS:
            raise RedactionError(f"A term can be at most {MAX_TERM_CHARS} characters.")
        if len(term) < 2:
            raise RedactionError("A term needs at least two characters.")
        if term.lower() not in {x.lower() for x in out}:
            out.append(term)
    if len(out) > MAX_TERMS:
        raise RedactionError(f"Use at most {MAX_TERMS} terms at a time.")
    return out


def parse_kinds(raw) -> list[str]:
    return [k for k in BUILT_IN if k in set(raw or [])]


def _value_rx(value: str, ci: bool) -> str:
    body = re.escape(value).replace(r"\ ", r"\s+")
    lead = r"(?<!\w)" if re.match(r"\w", value) else ""
    tail = r"(?!\w)" if re.search(r"\w$", value) else ""
    return ("(?i:" if ci else "(?:") + lead + body + tail + ")"


def _fields(t) -> dict[str, str]:
    return {"title": t.title or "", "participant": t.participant or "", "body": t.body or ""}


def detect(t, kinds: list[str], terms: list[str] | None = None, rule_terms: list[str] | None = None) -> list[Finding]:
    """What looks sensitive in interview ``t`` (anything with title, participant, body and segments)."""
    kinds = parse_kinds(kinds)
    texts = _fields(t)
    by_key: dict[str, Finding] = {}

    def add(kind: str, value: str, label: str, ci: bool = False, source: str = "found"):
        value = value.strip()
        if not value:
            return
        k = value.lower() if ci or kind in ("email", "term") else value
        old = by_key.get(k)
        if old is None or _PRIORITY[kind] < _PRIORITY[old.kind]:
            by_key[k] = Finding(kind, value, label, ci, source)

    for name, body in texts.items():
        if not body:
            continue
        if "payment" in kinds:
            for s, e, label in _payments(body):
                add("payment", body[s:e], label)
        if "email" in kinds:
            for m in _EMAIL.finditer(body):
                add("email", m.group(0), "[email]", ci=True)
        if "phone" in kinds:
            for s, e in _phones(body):
                add("phone", body[s:e], "[phone]")
        if "address" in kinds:
            for s, e in _addresses(body):
                add("address", body[s:e].rstrip(" ,."), "[address]")
    for term in rule_terms or []:
        add("term", term, TERM_LABEL, ci=True, source="workspace rules")
    for term in terms or []:
        if term.lower() not in by_key:
            add("term", term, TERM_LABEL, ci=True, source="your terms")
    if "name" in kinds:
        full = _names(t.participant, t.segments, [texts["body"]])
        numbered: dict[str, str] = {}
        for n in full:
            if n not in numbered:
                numbered[n] = f"[name {len(set(numbered.values())) + 1}]"
            add("name", n, numbered[n])
        for n in full:  # "Jane Doe" also finds "Jane" and "Doe" on their own
            words = n.split()
            if len(words) > 1:
                for w in words:
                    if len(w) >= 3 and w not in _NOT_NAMES and w not in numbered:
                        numbered[w] = numbered[n]
                        add("name", w, numbered[n])

    findings = list(by_key.values())
    # where each value is; a value with nowhere to be (a participant field with a generic name...) is dropped
    rx = _compile(findings)
    if rx is None:
        return []
    index = {f.key: f for f in findings}
    lookup = _lookup(findings)
    for name, body in texts.items():
        for m in rx.finditer(body):
            f = index.get(lookup(m.group(0)))
            if f is not None:
                f.places.append((name, m.start(), m.end()))
    findings = [f for f in findings if f.places]
    findings.sort(key=lambda f: (_PRIORITY[f.kind] if f.kind != "term" else 4,
                                 min((("title", "participant", "body").index(p[0]), p[1]) for p in f.places)))
    # names are numbered in the order they first appear
    if any(f.kind == "name" for f in findings):
        renumber: dict[str, str] = {}
        for f in sorted((f for f in findings if f.kind == "name"),
                        key=lambda f: min((("title", "participant", "body").index(p[0]), p[1]) for p in f.places)):
            if f.label not in renumber:
                renumber[f.label] = f"[name {len(renumber) + 1}]"
        for f in findings:
            if f.kind == "name":
                f.label = renumber[f.label]
    return findings


def _compile(findings: list[Finding]) -> re.Pattern | None:
    if not findings:
        return None
    parts = [_value_rx(f.value, f.ci) for f in sorted(findings, key=lambda f: -len(f.value))]
    return re.compile("|".join(parts))


def _lookup(findings: list[Finding]):
    exact = {f.value: f.key for f in findings if not f.ci}
    folded = {f.value.lower(): f.key for f in findings if f.ci}

    def find(matched: str) -> str | None:
        m = " ".join(matched.split())
        return exact.get(m) or folded.get(m.lower()) or exact.get(matched)
    return find


# --- replacing ----------------------------------------------------------------------------------------------------

class Replacer:
    """Replaces the chosen values with their labels in any text, and says where positions moved."""

    def __init__(self, findings: list[Finding]):
        self.findings = findings
        self.rx = _compile(findings)
        self.labels = {f.key: f.label for f in findings}
        self._find = _lookup(findings)

    def label_for(self, matched: str) -> str:
        key = self._find(matched)
        return self.labels.get(key, TERM_LABEL)

    def spans(self, s: str) -> list[tuple[int, int, str]]:
        if not s or self.rx is None:
            return []
        return [(m.start(), m.end(), self.label_for(m.group(0))) for m in self.rx.finditer(s)]

    def sub(self, s):
        if not isinstance(s, str) or not s or self.rx is None:
            return s
        return self.rx.sub(lambda m: self.label_for(m.group(0)), s)

    def text(self, s: str) -> tuple[str, "PosMap"]:
        spans = self.spans(s)
        return PosMap.build(s, spans)

    def deep(self, data):
        """Every string in a JSON-like value, replaced. Returns (new value, how many strings changed)."""
        n = 0

        def walk(x):
            nonlocal n
            if isinstance(x, str):
                y = self.sub(x)
                if y != x:
                    n += 1
                return y
            if isinstance(x, list):
                return [walk(v) for v in x]
            if isinstance(x, dict):
                return {k: walk(v) for k, v in x.items()}
            return x
        out = walk(data)
        return out, n


class PosMap:
    """Old position -> new position, for a text whose spans were replaced."""

    def __init__(self, spans: list[tuple[int, int, int]], old_len: int, new_len: int):
        self.spans, self.old_len, self.new_len = spans, old_len, new_len

    @classmethod
    def build(cls, s: str, spans: list[tuple[int, int, str]]) -> tuple[str, "PosMap"]:
        out, last, kept = [], 0, []
        for a, b, label in spans:
            out.append(s[last:a])
            out.append(label)
            kept.append((a, b, len(label)))
            last = b
        out.append(s[last:])
        new = "".join(out)
        return new, cls(kept, len(s), len(new))

    @property
    def changed(self) -> bool:
        return bool(self.spans)

    def pos(self, i: int, side: str = "start") -> int:
        d = 0
        for a, b, n in self.spans:
            if side == "start":
                if i < a:
                    return i + d
                if i < b:
                    return a + d
            else:
                if i <= a:
                    return i + d
                if i <= b:
                    return a + d + n
            d += n - (b - a)
        return min(i + d, self.new_len) if i <= self.old_len else self.new_len

    def touched(self, a: int, b: int) -> bool:
        return any(x < b and a < y for x, y, _ in self.spans)


def _remap_segments(r: Replacer, segments, m: PosMap, body: str):
    """Timed lines: their text and speaker, their place in the body, and their parts' word places."""
    if not isinstance(segments, list):
        return segments
    out = []
    for seg in segments:
        if not isinstance(seg, dict):
            out.append(seg)
            continue
        s = dict(seg)
        if isinstance(s.get("speaker"), str):
            s["speaker"] = r.sub(s["speaker"])
        if isinstance(s.get("text"), str):
            new_text, tm = r.text(s["text"])
            if tm.changed and s.get("parts"):
                parts = []
                for p in s["parts"]:
                    p = dict(p)
                    a, b = p.get("at", 0), p.get("at", 0) + p.get("len", 0)
                    na, nb = tm.pos(a, "start"), tm.pos(b, "end")
                    if nb <= na:
                        continue
                    low = []
                    for x, y in p.get("low") or []:
                        nx, ny = tm.pos(a + x, "start") - na, tm.pos(a + y, "end") - na
                        if ny > nx and not tm.touched(a + x, a + y):
                            low.append([nx, ny])
                    p.update(at=na, len=nb - na, low=low)
                    parts.append(p)
                s["parts"] = parts
            s["text"] = new_text
        if isinstance(s.get("offset"), int) and isinstance(s.get("length"), int):
            a, b = s["offset"], s["offset"] + s["length"]
            na, nb = m.pos(a, "start"), m.pos(b, "end")
            s["offset"], s["length"] = na, max(0, nb - na)
        out.append(s)
    return out


def _move_spot(d: dict, m: PosMap, old_body: str, new_body: str, text_key: str) -> None:
    """A highlight or citation (a dict with start/end offsets into the body) carried through the change, if it
    pointed at those words (a copy made before later corrections is left as it was)."""
    a, b = d.get("start_offset"), d.get("end_offset")
    if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a < b <= len(old_body):
        return
    if text_key in d and isinstance(d[text_key], str) and " ".join(old_body[a:b].split()) != " ".join(d[text_key].split()):
        from app import textmatch
        if textmatch.find_span(old_body[a:b], d[text_key]) is None:
            return
    s, e = m.pos(a, "start"), m.pos(b, "end")
    while s < e and new_body[s].isspace():
        s += 1
    while e > s and new_body[e - 1].isspace():
        e -= 1
    if e > s:
        d["start_offset"], d["end_offset"] = s, e
        if text_key in d and isinstance(d[text_key], str) and m.touched(a, b):
            d[text_key] = new_body[s:e]


def scrub_transcript_row(r: Replacer, item: dict, highlights: list[dict]) -> bool:
    """One interview as plain data (a version snapshot or a recycle-bin row) and its highlights. True if changed."""
    old_body = item.get("body") or ""
    new_body, m = r.text(old_body)
    changed = m.changed
    for f in ("title", "participant"):
        if isinstance(item.get(f), str):
            nv = r.sub(item[f])
            changed |= nv != item[f]
            item[f] = nv
    if m.changed:
        item["segments"] = _remap_segments(r, item.get("segments"), m, new_body)
        item["body"] = new_body
    for h in highlights:
        if isinstance(h.get("start_offset"), int) and isinstance(h.get("end_offset"), int) and m.changed:
            _move_spot(h, m, old_body, new_body, "text")
        if isinstance(h.get("text"), str):
            nv = r.sub(h["text"])
            changed |= nv != h["text"]
            h["text"] = nv
    return changed


# --- the whole redaction ------------------------------------------------------------------------------------------

def fingerprint(t) -> str:
    """What the person saw: the apply refuses if the interview changed since."""
    h = hashlib.sha256()
    for part in (t.title or "", t.participant or "", t.body or ""):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()[:24]


@dataclass
class Effects:
    """What a redaction changes (or would change) besides the interview itself, and what it leaves."""
    highlights: int = 0
    versions: int = 0
    quotes: int = 0           # report quotes and decision evidence, now and in their versions
    ai: int = 0               # AI themes, summaries and answers, questions across projects, evidence checks, tag suggestions
    bin: int = 0
    webhooks: int = 0
    exports: int = 0          # stored scheduled exports that include this interview
    exports_deleted: int = 0
    own_writing: list[tuple[str, str]] = field(default_factory=list)  # (what, link) where people wrote the values


def _quote_rows_sql(table: str, parent: str, parent_table: str) -> str:
    return (f"SELECT q.id, q.quote, q.transcript_title, q.participant FROM {table} q JOIN {parent_table} r "
            f"ON r.id = q.{parent} WHERE r.project_id = :pid AND (q.highlight_id = ANY(:hids) OR "
            f"(q.highlight_id IS NULL AND q.transcript_title = :title))")


def _scrub_quote_dict(r: Replacer, q: dict) -> bool:
    changed = False
    for f in ("quote", "transcript_title", "participant"):
        if isinstance(q.get(f), str):
            nv = r.sub(q[f])
            changed |= nv != q[f]
            q[f] = nv
    return changed


def run(db: Session, t: Transcript, findings: list[Finding], *, actor_id=None, write: bool,
        delete_exports: bool = False) -> Effects:
    """Redact ``findings`` from interview ``t`` and its copies (write=True), or only count what would change."""
    from app.models import Project, ScheduledExport

    r = Replacer(findings)
    eff = Effects()
    p = db.get(Project, t.project_id)
    if write:
        db.refresh(t, with_for_update=True)
        db.info["archive_edit_ok"] = True  # redaction may change an archived interview (app/retention.py)
    old_title, old_body = t.title, t.body
    new_body, m = r.text(old_body)
    hl = list(db.scalars(select(Highlight).where(Highlight.transcript_id == t.id)))
    hids = [h.id for h in hl]

    # the interview and its highlights
    for h in hl:
        d = {"start_offset": h.start_offset, "end_offset": h.end_offset, "text": h.text}
        if h.start_offset is not None and h.end_offset is not None and m.changed:
            _move_spot(d, m, old_body, new_body, "text")
        d["text"] = r.sub(d["text"])
        if (d["start_offset"], d["end_offset"], d["text"]) != (h.start_offset, h.end_offset, h.text):
            eff.highlights += 1
            if write:
                h.start_offset, h.end_offset, h.text = d["start_offset"], d["end_offset"], d["text"]
    if write:
        t.title = r.sub(t.title) or t.title
        t.participant = r.sub(t.participant)
        if m.changed:
            t.segments = _remap_segments(r, t.segments, m, new_body)
            t.body = new_body

    # version history of the interview
    for vid, snap in db.execute(text("SELECT id, snapshot FROM transcript_versions WHERE transcript_id = :id"),
                                {"id": t.id}).all():
        snap = copy.deepcopy(snap)
        if scrub_transcript_row(r, snap.setdefault("item", {}), snap.get("highlights") or []):
            eff.versions += 1
            if write:
                db.execute(text("UPDATE transcript_versions SET snapshot = CAST(:s AS jsonb) WHERE id = :id"),
                           {"s": json.dumps(snap), "id": vid})

    # quotes copied into reports and decision notes, and their versions
    params = {"pid": t.project_id, "hids": hids, "title": old_title}
    for table, parent, parent_table in (("report_quotes", "report_id", "reports"),
                                        ("decision_evidence", "decision_id", "decisions")):
        for row in db.execute(text(_quote_rows_sql(table, parent, parent_table)), params).mappings().all():
            q = dict(row)
            if _scrub_quote_dict(r, q):
                eff.quotes += 1
                if write:
                    db.execute(text(f"UPDATE {table} SET quote = :quote, transcript_title = :transcript_title, "
                                    f"participant = :participant WHERE id = :id"), q)
    hid_set = {str(i) for i in hids}
    for vtable, key, parent_table, fk in (("report_versions", "quotes", "reports", "report_id"),
                                          ("decision_versions", "evidence", "decisions", "decision_id")):
        rows = db.execute(text(f"SELECT v.id, v.snapshot FROM {vtable} v JOIN {parent_table} x ON x.id = v.{fk} "
                               f"WHERE x.project_id = :pid"), {"pid": t.project_id}).all()
        for vid, snap in rows:
            snap = copy.deepcopy(snap)
            hit = False
            for q in snap.get(key) or []:
                if str(q.get("highlight_id")) in hid_set or (q.get("highlight_id") is None
                                                             and q.get("transcript_title") == old_title):
                    hit |= _scrub_quote_dict(r, q)
            if hit:
                eff.quotes += 1
                if write:
                    db.execute(text(f"UPDATE {vtable} SET snapshot = CAST(:s AS jsonb) WHERE id = :id"),
                               {"s": json.dumps(snap), "id": vid})

    # AI results: places of quotes from this interview move with the words, every string is redacted
    def ai_json(data):
        data = copy.deepcopy(data)
        if m.changed:
            def walk(x):
                if isinstance(x, dict):
                    if x.get("transcript_id") == str(t.id):
                        _move_spot(x, m, old_body, new_body, "quote")
                    for v in x.values():
                        walk(v)
                elif isinstance(x, list):
                    for v in x:
                        walk(v)
            walk(data)
        return r.deep(data)

    for res in db.scalars(select(AIResult).where(AIResult.project_id == t.project_id)):
        data = copy.deepcopy(res.result or {})
        if res.kind == "summary" and res.transcript_id == t.id and m.changed:
            for kp in data.get("key_points") or []:
                if isinstance(kp, dict):
                    _move_spot(kp, m, old_body, new_body, "quote")
        new, n = ai_json(data)
        q = r.sub(res.question)
        if n or q != res.question or new != res.result:
            eff.ai += 1
            if write:
                res.result, res.question = new, q
    # AI tag suggestions on this interview (app/ai/tag_suggest.py): quotes and reasons. A suggestion still waiting
    # is dropped (asking again suggests from the redacted text); a decided one is kept, so it isn't suggested again.
    from app.models import TagSuggestion
    seen = set()
    for sg in db.scalars(select(TagSuggestion).where(TagSuggestion.transcript_id == t.id)
                         .order_by(TagSuggestion.created_at)):
        d = {"start_offset": sg.start_offset, "end_offset": sg.end_offset, "quote": sg.quote}
        if m.changed:
            _move_spot(d, m, old_body, new_body, "quote")
        d["quote"], reason = r.sub(d["quote"]), r.sub(sg.reason)
        key = (sg.tag_id, d["start_offset"], d["end_offset"])
        changed = (d["start_offset"], d["end_offset"], d["quote"], reason) != \
            (sg.start_offset, sg.end_offset, sg.quote, sg.reason)
        if changed:
            eff.ai += 1
        if write and (key in seen or (changed and sg.status == "pending")):
            db.delete(sg)
        elif write and changed:
            sg.start_offset, sg.end_offset, sg.quote, sg.reason = d["start_offset"], d["end_offset"], d["quote"], reason
        seen.add(key)
    if write:
        db.flush()

    for table, cols in (("cross_answers", "question"), ("evidence_checks", "claim")):
        for rid, data, words in db.execute(text(f"SELECT id, result, {cols} FROM {table} WHERE workspace_id = :ws"),
                                           {"ws": p.workspace_id}).all():
            new, n = ai_json(data or {})
            nw = r.sub(words)
            if n or nw != words or new != data:
                eff.ai += 1
                if write:
                    db.execute(text(f"UPDATE {table} SET result = CAST(:r AS jsonb), {cols} = :w WHERE id = :id"),
                               {"r": json.dumps(new), "w": nw, "id": rid})

    # this interview's highlights waiting in the recycle bin, and other binned projects' answers across projects
    for bid, kind, title, detail, snap in db.execute(text(
            "SELECT id, kind, title, detail, snapshot FROM bin_items WHERE project_id = :pid "
            "OR (workspace_id = :ws AND kind = 'project')"), {"pid": t.project_id, "ws": p.workspace_id}).all():
        snap = copy.deepcopy(snap)
        tables = snap.get("tables") or {}
        hit = False
        mine = set()
        for h in tables.get("highlights") or []:
            if h.get("transcript_id") == str(t.id):
                mine.add(str(h.get("id")))
                before = (h.get("start_offset"), h.get("end_offset"), h.get("text"))
                if m.changed:
                    _move_spot(h, m, old_body, new_body, "text")
                h["text"] = r.sub(h.get("text"))
                hit |= before != (h.get("start_offset"), h.get("end_offset"), h.get("text"))
        for qt in ("report_quotes", "decision_evidence"):
            for q in tables.get(qt) or []:
                if str(q.get("highlight_id")) in hid_set | mine or (q.get("highlight_id") is None
                                                                      and q.get("transcript_title") == old_title):
                    hit |= _scrub_quote_dict(r, q)
        for vt, key in (("report_versions", "quotes"), ("decision_versions", "evidence")):  # binned with their report
            for v in tables.get(vt) or []:
                for q in (v.get("snapshot") or {}).get(key) or []:
                    if str(q.get("highlight_id")) in hid_set | mine or (q.get("highlight_id") is None
                                                                          and q.get("transcript_title") == old_title):
                        hit |= _scrub_quote_dict(r, q)
        for sg in tables.get("tag_suggestions") or []:  # binned with their highlight
            if sg.get("transcript_id") == str(t.id):
                before = dict(sg)
                if m.changed:
                    _move_spot(sg, m, old_body, new_body, "quote")
                sg["quote"], sg["reason"] = r.sub(sg.get("quote")), r.sub(sg.get("reason"))
                hit |= before != sg
        for at, col in (("cross_answers", "question"), ("evidence_checks", "claim")):  # binned with a project
            for row in tables.get(at) or []:
                new, n = ai_json(row.get("result") or {})
                nw = r.sub(row.get(col))
                if n or nw != row.get(col) or new != row.get("result"):
                    row["result"], row[col] = new, nw
                    hit = True
        root_mine = kind == "highlight" and str((snap.get("root") or [None, None])[1]) in mine
        new_title, new_detail = (r.sub(title), r.sub(detail)) if root_mine else (title, detail)
        if hit or (new_title, new_detail) != (title, detail):
            eff.bin += 1
            if write:
                db.execute(text("UPDATE bin_items SET snapshot = CAST(:s AS jsonb), title = :t, detail = :d "
                                "WHERE id = :id"), {"s": json.dumps(snap), "t": new_title, "d": new_detail, "id": bid})

    # webhook messages still stored
    for did, payload in db.execute(text(
            "SELECT d.id, d.payload FROM webhook_deliveries d JOIN webhook_endpoints e ON e.id = d.endpoint_id "
            "WHERE e.workspace_id = :ws"), {"ws": p.workspace_id}).all():
        new, n = r.deep(payload)
        if n:
            eff.webhooks += 1
            if write:
                db.execute(text("UPDATE webhook_deliveries SET payload = CAST(:p AS jsonb) WHERE id = :id"),
                           {"p": json.dumps(new), "id": did})

    # stored scheduled exports that hold the interview as it was
    exports = list(db.scalars(select(ScheduledExport.id).where(ScheduledExport.workspace_id == p.workspace_id,
                                                               any_(ScheduledExport.transcript_ids) == t.id)))
    eff.exports = len(exports)
    if write and delete_exports and exports:
        db.execute(text("DELETE FROM scheduled_exports WHERE id = ANY(:ids)"), {"ids": exports})
        eff.exports_deleted = len(exports)

    eff.own_writing = own_writing(db, t, r, hids)
    if write:
        db.info.setdefault("versions_notes", {})[("transcript", t.id)] = VERSION_NOTE
        from app import versions
        versions.touch(db, "transcript", t.id)
    return eff


def own_writing(db: Session, t: Transcript, r: Replacer, hids: list) -> list[tuple[str, str]]:
    """Places in the project where people wrote one of the values themselves. Listed, never changed."""
    if r.rx is None:
        return []
    out: list[tuple[str, str]] = []
    pid = t.project_id
    for hid, note in db.execute(text("SELECT id, note FROM highlights WHERE project_id = :pid AND note IS NOT NULL"),
                                {"pid": pid}).all():
        if r.rx.search(note or ""):
            out.append(("A highlight note", f"/p/{pid}/h/{hid}"))
    for cid, body, hl, tr, rep, dec in db.execute(text(
            "SELECT id, body, highlight_id, transcript_id, report_id, decision_id FROM comments "
            "WHERE project_id = :pid AND deleted_at IS NULL"), {"pid": pid}).all():
        if r.rx.search(body or ""):
            link = (f"/p/{pid}/h/{hl}" if hl else f"/p/{pid}/t/{tr}" if tr else f"/p/{pid}/r/{rep}" if rep
                    else f"/p/{pid}/d/{dec}")
            out.append(("A comment", link + f"#c-{cid}"))
    for rid, *fields in db.execute(text(
            "SELECT r.id, r.title, r.summary, r.objectives, r.limitations, r.recommendations, "
            "coalesce((SELECT string_agg(f.title || ' ' || f.body, ' ') FROM report_findings f "
            "WHERE f.report_id = r.id), '') FROM reports r WHERE r.project_id = :pid"), {"pid": pid}).all():
        if any(r.rx.search(x or "") for x in fields):
            out.append(("A report", f"/p/{pid}/r/{rid}"))
    for did, *fields in db.execute(text(
            "SELECT id, title, question, outcome, rationale, coalesce(decided_by, '') FROM decisions "
            "WHERE project_id = :pid"), {"pid": pid}).all():
        if any(r.rx.search(x or "") for x in fields):
            out.append(("A decision note", f"/p/{pid}/d/{did}"))
    return out


def chosen(findings: list[Finding], keys: list[str]) -> list[Finding]:
    want = set(keys)
    return [f for f in findings if f.key in want]


def snippets(t, f: Finding, width: int = 48) -> list[tuple[str, str, str, str]]:
    """Up to MAX_PLACES (where, before, the value, after) to show a value in context."""
    texts = _fields(t)
    out = []
    for where, a, b in f.places[:MAX_PLACES]:
        s = texts[where]
        before = s[max(0, a - width):a]
        after = s[b:b + width]
        if a - width > 0:
            before = "…" + before.split(" ", 1)[-1] if " " in before else "…" + before
        if b + width < len(s):
            after = (after.rsplit(" ", 1)[0] if " " in after else after) + "…"
        out.append((where, " ".join(before.split("\n")), s[a:b], " ".join(after.split("\n"))))
    return out


def label_summary(findings: list[Finding]) -> dict[str, int]:
    """How many values of each kind, for the activity log (never the values)."""
    out: dict[str, int] = {}
    for f in findings:
        out[f.kind] = out.get(f.kind, 0) + 1
    return out


def last_redacted(db: Session, t: Transcript):
    """(when, who id) of the newest redaction of ``t`` in its history, or None."""
    row = db.execute(text("SELECT saved_at, saved_by FROM transcript_versions WHERE transcript_id = :id AND note = :n "
                          "ORDER BY saved_at DESC LIMIT 1"), {"id": t.id, "n": VERSION_NOTE}).first()
    return row


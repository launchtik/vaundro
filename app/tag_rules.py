"""Tagging rules (master plan step 70a): words or phrases that put a tag on a highlight, with no AI call.

A rule is a tag and a list of phrases ("too expensive", "price", "costs too much" -> Pricing). When a new highlight's
words contain any of the phrases, the tag goes on it. Matching ignores case, curly quotes and extra spaces, and
takes whole words only, so "price" matches "the price is" but not "priceless". A phrase that should match more
forms is written out ("price", "prices", "pricing").

A rule can also look at new interviews: each sentence of a new interview that contains a phrase becomes a highlight
with the tag (source "rule"), at most MAX_PER_INTERVIEW of them an interview. Off by default.

Rules run when highlights and interviews are added, whatever adds them (the page, the API, an import, a
transcription), as part of the same change (``on_flush``, called from the session hook in app/webhooks.py, so a
webhook sees the rule's tag). Existing highlights are only tagged when someone presses "Apply to existing
highlights", after the preview shows what would change. A workspace tag's rule works in every project; a project
tag's rule only in its project.

This is separate from AI tag suggestions (step 63): no rule ever calls an AI provider, and nothing a rule does
needs one.

Roles: editors and owners make and change rules, everyone in the workspace can read them. Every change, and every
"apply to existing", is in the activity log. Plans: the "tagging_rules" feature (Team, Business, every self-hosted
install). When a plan stops including it, rules are kept but don't run, and can still be turned off or deleted;
tags a rule already added stay.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Highlight, Project, Tag, TagRule, Transcript, Workspace
from app.textmatch import _normalize_with_map, ms_at_offset

FEATURE = "tagging_rules"
MAX_RULES = 100
MAX_PHRASES = 30
PHRASE_MAX = 100
MAX_PER_INTERVIEW = 100
SCAN_LIMIT = 20_000      # highlights looked at by a preview or "apply to existing"
SAMPLES = 10


class RuleError(ValueError):
    """Something a person asked for that can't be done; the message says why."""


def parse_phrases(text: str) -> list[str]:
    out: list[str] = []
    for line in (text or "").replace("\r", "\n").split("\n"):
        p = " ".join(line.split())
        if not p:
            continue
        if len(p) > PHRASE_MAX:
            raise RuleError(f"Keep each phrase under {PHRASE_MAX} characters.")
        if not re.search(r"\w", p):
            raise RuleError(f"\u201c{p}\u201d has no letters or numbers to match.")
        if p.lower() not in (o.lower() for o in out):
            out.append(p)
    if not out:
        raise RuleError("Write at least one word or phrase, one per line.")
    if len(out) > MAX_PHRASES:
        raise RuleError(f"A rule can have up to {MAX_PHRASES} phrases.")
    return out


def pattern(phrases: list[str]) -> re.Pattern:
    """One regular expression for the phrases, run on text normalized like textmatch does."""
    parts = sorted({_normalize_with_map(p)[0] for p in phrases}, key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(p) for p in parts if p) + r")(?!\w)")


def matches(pat: re.Pattern, text: str) -> bool:
    return bool(pat.search(_normalize_with_map(text or "")[0]))


def tag_usable(tag: Tag, project: Project) -> bool:
    return tag.workspace_id == project.workspace_id and tag.project_id in (None, project.id)


# --- sentences in a new interview ---------------------------------------------------------------------------------

_SPEAKER = re.compile(r"^[^\n:]{1,40}:[ \t]+")
_SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?]+|$)", re.M)


def sentences(body: str):
    """(start, end) of each sentence, without a leading "Speaker:" label or the spaces around it."""
    pos = 0
    for line in body.split("\n"):
        start_of_line = pos
        pos += len(line) + 1
        skip = _SPEAKER.match(line)
        offset = skip.end() if skip else 0
        for m in _SENTENCE.finditer(line, offset):
            s, e = m.start(), m.end()
            while s < e and line[s].isspace():
                s += 1
            while e > s and line[e - 1].isspace():
                e -= 1
            if e - s >= 3:
                yield start_of_line + s, start_of_line + e


# --- running on new highlights and interviews ---------------------------------------------------------------------

@dataclass
class _Live:
    rule: TagRule
    tag: Tag
    pat: re.Pattern


def _live_rules(session: Session, workspace_ids) -> dict[uuid.UUID, list[_Live]]:
    from app import billing
    out: dict[uuid.UUID, list[_Live]] = {}
    rows = session.execute(select(TagRule, Tag).join(Tag, Tag.id == TagRule.tag_id)
                           .where(TagRule.workspace_id.in_(list(workspace_ids)), TagRule.enabled.is_(True))
                           .order_by(TagRule.created_at)).all()
    allowed: dict = {}
    for rule, tag in rows:
        if rule.workspace_id not in allowed:
            allowed[rule.workspace_id] = billing.allows(session, session.get(Workspace, rule.workspace_id), FEATURE)
        if allowed[rule.workspace_id]:
            out.setdefault(rule.workspace_id, []).append(_Live(rule, tag, pattern(rule.phrases)))
    return out


def on_flush(session: Session, transcripts: list[Transcript], highlights: list[Highlight]) -> None:
    pids = {o.project_id for o in (*transcripts, *highlights) if o.project_id}
    if not pids:
        return
    with session.no_autoflush:
        projects = {p.id: p for p in session.scalars(select(Project).where(Project.id.in_(pids)))}
        rules = _live_rules(session, {p.workspace_id for p in projects.values()})
        if not rules:
            return
        marks = session.info.setdefault("rule_tags", {})
        for h in highlights:
            p = projects.get(h.project_id)
            for live in rules.get(p.workspace_id, []) if p else []:
                if tag_usable(live.tag, p) and live.tag not in h.tags and matches(live.pat, h.text):
                    h.tags.append(live.tag)
                    marks.setdefault(id(h), set()).add(live.tag.id)
                    live.rule.tagged_count += not p.private  # the count is shown to everyone: private ones stay out
        for t in transcripts:
            p = projects.get(t.project_id)
            wanted = [lv for lv in rules.get(p.workspace_id, []) if lv.rule.new_interviews and tag_usable(lv.tag, p)] \
                if p else []
            if wanted and t.body:
                _highlight_sentences(session, t, p, wanted, marks)


def _highlight_sentences(session: Session, t: Transcript, p: Project, wanted: list[_Live], marks: dict) -> None:
    made = 0
    for s, e in sentences(t.body):
        if made >= MAX_PER_INTERVIEW:
            break
        text = t.body[s:e]
        tags = [lv for lv in wanted if matches(lv.pat, text)]
        if not tags:
            continue
        h = Highlight(project_id=p.id, transcript=t, start_offset=s, end_offset=e, text=text,
                      start_ms=ms_at_offset(t.segments, s), source="rule", tags=[lv.tag for lv in tags])
        session.add(h)
        marks[id(h)] = {lv.tag.id for lv in tags}
        for lv in tags:
            lv.rule.tagged_count += not p.private
        made += 1


# --- managing rules -----------------------------------------------------------------------------------------------

def rules_for(db: Session, workspace_id: uuid.UUID) -> list[tuple[TagRule, Tag]]:
    return list(db.execute(select(TagRule, Tag).join(Tag, Tag.id == TagRule.tag_id)
                           .where(TagRule.workspace_id == workspace_id).order_by(Tag.name, TagRule.created_at)).all())


def check_tag(db: Session, ws: Workspace, tag_id) -> Tag:
    try:
        tag = db.get(Tag, uuid.UUID(str(tag_id)))
    except ValueError:
        tag = None
    if tag is None or tag.workspace_id != ws.id:
        raise RuleError("Pick a tag from this workspace.")
    return tag


def create(db: Session, ws: Workspace, user_id, tag: Tag, phrases: list[str], new_interviews: bool) -> TagRule:
    n = len(rules_for(db, ws.id))
    if n >= MAX_RULES:
        raise RuleError(f"A workspace can have up to {MAX_RULES} tagging rules.")
    rule = TagRule(workspace_id=ws.id, tag_id=tag.id, phrases=phrases, new_interviews=new_interviews,
                   created_by=user_id)
    db.add(rule)
    db.flush()
    return rule


@dataclass
class Preview:
    phrases: list[str]
    tag: Tag
    looked_at: int = 0
    would_tag: int = 0
    already: int = 0
    samples: list[tuple[Highlight, Project]] = field(default_factory=list)
    sentences: int | None = None       # matching sentences in recent interviews (rules that look at interviews)
    interviews_looked_at: int = 0
    capped: bool = False


def _scope(db: Session, ws: Workspace, tag: Tag, hidden: list) -> list[Project]:
    q = select(Project).where(Project.workspace_id == ws.id)
    if tag.project_id:
        q = q.where(Project.id == tag.project_id)
    if hidden:
        q = q.where(Project.id.notin_(hidden))
    return list(db.scalars(q))


def _candidates(db: Session, projects: list[Project]):
    if not projects:
        return []
    return db.scalars(select(Highlight).where(Highlight.project_id.in_([p.id for p in projects]))
                      .order_by(Highlight.created_at.desc()).limit(SCAN_LIMIT + 1)).all()


def preview(db: Session, ws: Workspace, tag: Tag, phrases: list[str], new_interviews: bool, hidden: list) -> Preview:
    """What a rule would do to the highlights (and interviews) the person can see. Changes nothing."""
    pat = pattern(phrases)
    projects = _scope(db, ws, tag, hidden)
    names = {p.id: p for p in projects}
    out = Preview(phrases, tag)
    rows = _candidates(db, projects)
    out.capped = len(rows) > SCAN_LIMIT
    for h in rows[:SCAN_LIMIT]:
        out.looked_at += 1
        if not matches(pat, h.text):
            continue
        if any(t.id == tag.id for t in h.tags):
            out.already += 1
            continue
        out.would_tag += 1
        if len(out.samples) < SAMPLES:
            out.samples.append((h, names[h.project_id]))
    if new_interviews and projects:
        out.sentences = 0
        ts = db.scalars(select(Transcript).where(Transcript.project_id.in_(list(names)))
                        .order_by(Transcript.created_at.desc()).limit(50))
        for t in ts:
            out.interviews_looked_at += 1
            out.sentences += sum(1 for s, e in sentences(t.body or "") if matches(pat, t.body[s:e]))
    return out


def apply_existing(db: Session, ws: Workspace, rule: TagRule, tag: Tag, hidden: list) -> int:
    """Put the rule's tag on existing highlights it matches, in projects the person can see. The caller audits
    and commits."""
    pat = pattern(rule.phrases)
    private = set(db.scalars(select(Project.id).where(Project.workspace_id == ws.id, Project.private.is_(True))))
    n = 0
    for h in _candidates(db, _scope(db, ws, tag, hidden))[:SCAN_LIMIT]:
        if tag not in h.tags and matches(pat, h.text):
            h.tags.append(tag)
            db.info.setdefault("rule_tags", {}).setdefault(id(h), set()).add(tag.id)
            n += 1
            rule.tagged_count += h.project_id not in private
    return n

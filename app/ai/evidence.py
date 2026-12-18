"""Evidence comparison and contradiction flags: weigh a claim or a decision against the research.

The plan feature "evidence_ai" (Team and Business on the hosted service; every self-hosted server has it). It runs on
the workspace's own AI settings (bring your own key; there are no Vaundro AI credits).

Someone writes a claim ("Teams of three find the price too high") or starts from a decision note, and picks one or
more projects they can see. The model reads the same material as a question across projects (app/ai/cross.py: the
team's highlights first, then interview passages, best match first, one project at a time) and returns:

- evidence: quotes for or against the claim, each marked as said outright ("explicit") or read between the lines
  ("inferred");
- contradictions: pairs of quotes that can't both be true as said, each side its own quote.

Nothing the model says is counted as it says it. Every quote is looked up again (cross.Checker): a quote that isn't
found word for word is shown with a warning and left out of every count, and a contradiction is shown only when both
of its quotes are found. Which interview and participant a quote belongs to comes from where it was found, never from
the model. The counts then work per interview, not per quote, so one talkative participant can't look like many:

    for, said outright · for, only inferred · against, said outright · against, only inferred · both ways
    · read in full and didn't discuss it · not read in full (too much material)

Explicit statements, inferred feelings and missing evidence stay apart, and the page says plainly that a count of
interviews is not statistical proof.

Privacy is the same as across projects: only projects the asker can see are read; a check keeps the list of
projects whose material was sent (`evidence_checks.project_ids`) and is shown only to people who can see all of
them; deleting one of those projects deletes the check (migration 0032). A check started from a decision note keeps
the note's id; deleting the note keeps the check, under the claim it was run with.
"""
from __future__ import annotations

import re
import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth, billing, spread
from app.ai import cross
from app.ai import team
from app.ai.analysis import SYSTEM, passages_for
from app.ai.providers import AIError, AIProvider, get_provider
from app.config import get_settings
from app.models import Decision, DecisionEvidence, EvidenceCheck, Project, Transcript, User, Workspace
from app.textmatch import find_span

FEATURE = "evidence_ai"
MAX_CLAIM = 2000
MAX_EVIDENCE = 40
MAX_FLAGS = 12
MAX_LIMITATIONS = 6
STANCES = ("supports", "contradicts")
BASES = ("explicit", "inferred")

_QUOTE = {"type": "object",
          "properties": {"source_id": {"type": "string", "description": "An H or P id from the material"},
                         "quote": {"type": "string", "description": "Copied word for word from that item"}},
          "required": ["source_id", "quote"], "additionalProperties": False}

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string",
                    "description": "Two or three plain sentences on where the evidence points and how strong it is. "
                                   "No item ids, no percentages."},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source_id": {"type": "string", "description": "An H or P id from the material"},
                    "quote": {"type": "string", "description": "Copied word for word from that item"},
                    "stance": {"type": "string", "enum": list(STANCES)},
                    "basis": {"type": "string", "enum": list(BASES),
                              "description": "explicit: the participant says it outright. inferred: you read it "
                                             "from how they talk or what they do, but they don't say it."},
                    "why": {"type": "string", "description": "One short sentence: how this bears on the claim"},
                },
                "required": ["source_id", "quote", "stance", "basis", "why"],
                "additionalProperties": False,
            },
        },
        "contradictions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"first": _QUOTE, "second": _QUOTE,
                               "explanation": {"type": "string",
                                               "description": "One or two sentences: why both can't be true as said"}},
                "required": ["first", "second", "explanation"],
                "additionalProperties": False,
            },
        },
        "limitations": {"type": "array", "items": {"type": "string"},
                        "description": "What this material can't tell, in plain sentences without item ids (at most 4)"},
    },
    "required": ["summary", "evidence", "contradictions", "limitations"],
    "additionalProperties": False,
}

_IDS = re.compile(r"\s*\[?\b[HP]\d{1,5}\b\]?")


def allowed(db: Session, ws: Workspace, st=None) -> bool:
    return billing.allows(db, ws, FEATURE, st)


def _clean(s, limit: int) -> str:
    return " ".join(_IDS.sub("", str(s or "")).split())[:limit]


def claim_for_decision(d: Decision) -> str:
    """The claim a check of a decision note weighs: its title, and its research question when it has one."""
    claim = d.title
    if d.question:
        claim += "\nResearch question: " + " ".join(d.question.split())
    return claim[:MAX_CLAIM]


def _prompt(claim: str, projects: list[Project], items, passages, per_project, names) -> str:
    """Same material and layout as a question across projects; only the task and the instructions differ."""
    lines = [
        "TASK: evidence check",
        f"CLAIM: {' '.join(claim.split())}",
        "PROJECTS: " + "; ".join(p.name for p in projects),
        "Weigh the claim against the highlights and interviews below. Under evidence, list quotes that support or "
        "contradict it, each copied word for word from the item you name, at most one or two per interview. Mark a "
        "quote explicit only when the participant says it outright; when you are reading a feeling or a reason "
        "between the lines, mark it inferred. Leave out anything that does not bear on the claim: a participant "
        "who never talks about it is not evidence against it.",
        "Under contradictions, flag pairs of quotes that cannot both be true as said: two participants who say "
        "opposite things about the same point, or one participant who says one thing and later the opposite. Do not "
        "flag quotes that only differ in emphasis, or that are about different things. Each side is its own quote. "
        "Flag nothing if nothing contradicts.",
        "In the summary, say where the evidence points and how much there is, in plain words. Never give "
        "percentages or call a count proof: these are a handful of interviews, not a survey. Under limitations, "
        "say what this material can't tell.",
        *cross.left_out_line(projects, per_project),
        *cross.material_lines(items, passages, names),
    ]
    return "\n".join(lines)


def _interview_rows(evidence: list[dict], read_ids: set[str], all_t: dict[str, tuple]) -> dict:
    """Per interview, where it stands, and the counts in each group (interviews and participants)."""
    by_t: dict[str, list[dict]] = defaultdict(list)
    for e in evidence:
        if e["verified"] and e.get("transcript_id"):
            by_t[e["transcript_id"]].append(e)
    groups: dict[str, list[str]] = {k: [] for k in ("for_explicit", "for_inferred", "against_explicit",
                                                     "against_inferred", "both", "not_discussed", "not_read")}
    for tid, es in by_t.items():
        stances = {e["stance"] for e in es}
        if stances == {"supports", "contradicts"}:
            groups["both"].append(tid)
        else:
            side = "for" if stances == {"supports"} else "against"
            explicit = any(e["basis"] == "explicit" for e in es)
            groups[f"{side}_{'explicit' if explicit else 'inferred'}"].append(tid)
    for tid in all_t:
        if tid not in by_t:
            groups["not_discussed" if tid in read_ids else "not_read"].append(tid)
    out = {}
    for k, tids in groups.items():
        s = spread.from_interviews([(t, all_t[t][1]) for t in tids if t in all_t])
        out[k] = {"interviews": s.interviews, "participants": s.participants, "unnamed": s.unnamed,
                  "transcript_ids": tids}
    return out


def check(db: Session, ws: Workspace, user: User, claim: str = "", project_ids: list[uuid.UUID] | None = None,
          decision_id: uuid.UUID | None = None, provider: AIProvider | None = None, st=None) -> EvidenceCheck:
    """Weigh ``claim`` (or the decision note ``decision_id``) against ``project_ids`` (default: every project
    ``user`` can see; for a decision, its own project) and save the result. The caller checks the editor role;
    this checks the plan and which projects the person may see."""
    billing.require(db, ws, FEATURE, st)
    visible = cross.visible_projects(db, user, ws)
    by_id = {p.id: p for p in visible}
    decision = None
    pinned: frozenset[uuid.UUID] = frozenset()
    if decision_id:
        decision = db.get(Decision, decision_id)
        if decision is None or decision.project_id not in by_id:
            raise AIError("That decision note wasn't found. Reload the page and try again.", 404)
        pinned = frozenset(db.scalars(select(DecisionEvidence.highlight_id).where(
            DecisionEvidence.decision_id == decision.id, DecisionEvidence.highlight_id.is_not(None))))
    claim = " ".join((claim or "").split())
    if decision and not claim:
        claim = claim_for_decision(decision)
    if not claim:
        raise AIError("Write the claim to check.", 422)
    if len(claim) > MAX_CLAIM:
        raise AIError("Keep the claim under 2,000 characters.", 422)
    if project_ids:
        wanted = set(project_ids) | ({decision.project_id} if decision else set())  # a decision's own project, always
        projects = [p for p in visible if p.id in wanted]
        if len(projects) != len(wanted):
            raise AIError("One of the chosen projects wasn't found. Reload the page and choose again.", 404)
    elif decision:
        projects = [by_id[decision.project_id]]
    else:
        projects = visible
    if not projects:
        raise AIError("Choose at least one project.", 422)

    provider = provider or get_provider(db, ws.id)
    names = {p.id: p for p in projects}
    items, transcripts, per_project = cross._material(db, projects, claim, get_settings().ai_max_input_chars - 6000,
                                                      pinned)
    passages = passages_for(transcripts)
    if not items and not passages:
        total = sum(v["interviews_total"] + v["highlights_total"] for v in per_project.values())
        raise AIError("These projects have no interviews or highlights yet." if total == 0 else
                      "Nothing in these projects uses the words in this claim, and they are too large to read in "
                      "full. Try other words.", 422)
    data = provider.generate_json(system=team.system_for(db, ws.id, SYSTEM), prompt=_prompt(claim, projects, items, passages, per_project, names),
                                  schema=SCHEMA)
    checker = cross.Checker(items, passages, transcripts, names)

    evidence, seen = [], set()
    for e in (data.get("evidence") or [])[:MAX_EVIDENCE]:
        quote = str(e.get("quote", "")).strip()
        stance, basis = e.get("stance"), e.get("basis")
        if not quote or stance not in STANCES:
            continue
        cite = checker.cite(str(e.get("source_id", "")), quote)
        key = (cite.get("transcript_id"), cite.get("start_offset"), cite.get("highlight_id"), quote.lower(), stance)
        if key in seen:
            continue
        seen.add(key)
        evidence.append({"n": len(evidence) + 1, "quote": quote, "stance": stance,
                         "basis": basis if basis in BASES else "inferred", "why": _clean(e.get("why"), 300), **cite})

    flags, dropped = [], 0
    for c in data.get("contradictions") or []:
        if len(flags) >= MAX_FLAGS:
            break
        sides = []
        for key in ("first", "second"):
            side = c.get(key) or {}
            quote = str(side.get("quote", "")).strip()
            sides.append({"quote": quote, **checker.cite(str(side.get("source_id", "")), quote)})
        a, b = sides
        same_spot = (a.get("transcript_id") == b.get("transcript_id") and a.get("start_offset") is not None
                     and a.get("start_offset") == b.get("start_offset")) or (
            a.get("highlight_id") and a.get("highlight_id") == b.get("highlight_id")) or (
            find_span(a["quote"], b["quote"]) is not None or find_span(b["quote"], a["quote"]) is not None)
        if not (a["verified"] and b["verified"]) or same_spot:
            dropped += 1  # a flag needs two real, different quotes; it is never shown on one side alone
            continue
        ka = spread.participant_key(a.get("transcript_id"), a.get("participant"))
        kb = spread.participant_key(b.get("transcript_id"), b.get("participant"))
        flags.append({"n": len(flags) + 1, "first": a, "second": b,
                      "explanation": _clean(c.get("explanation"), 500),
                      "same_person": bool(ka and ka == kb)})

    read_ids = {str(t.id) for t in transcripts}
    pids = [p.id for p in projects]
    all_t = {str(i): (pid, participant) for i, pid, participant in db.execute(
        select(Transcript.id, Transcript.project_id, Transcript.participant).where(Transcript.project_id.in_(pids)))}
    verified = [e for e in evidence if e["verified"]]
    result = {
        "claim": claim,
        "summary": _clean(data.get("summary"), 1500),
        "evidence": evidence,
        "contradictions": flags,
        "limitations": [x for x in (_clean(s, 400) for s in (data.get("limitations") or [])[:MAX_LIMITATIONS]) if x],
        "interviews": _interview_rows(evidence, read_ids, all_t),
        "unlinked": sum(1 for e in verified if not e.get("transcript_id")),
        "projects": [{"id": str(p.id), "name": p.name, **per_project[p.id]} for p in projects],
        "scope": {k: sum(v[k] for v in per_project.values())
                  for k in ("interviews_sent", "interviews_total", "highlights_sent", "highlights_total")},
    }
    if unverified := sum(1 for e in evidence if not e["verified"]):
        result["unverified"] = unverified
    if dropped:
        result["dropped_contradictions"] = dropped
    if decision is not None:
        result["decision_title"] = decision.title
    row = EvidenceCheck(workspace_id=ws.id, asked_by=user.id, decision_id=decision.id if decision else None,
                        claim=claim, project_ids=pids, result=result, provider=provider.name, model=provider.model)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _visible_q(db: Session, ws: Workspace, user: User):
    hidden = auth.hidden_project_ids(db, user, [ws.id])
    q = select(EvidenceCheck).where(EvidenceCheck.workspace_id == ws.id)
    if hidden:
        q = q.where(~EvidenceCheck.project_ids.overlap(hidden))
    return q


def checks_for(db: Session, ws: Workspace, user: User, limit: int = 20,
               decision_id: uuid.UUID | None = None) -> list[EvidenceCheck]:
    """Saved checks this person may read, newest first: only those whose every project they can see."""
    q = _visible_q(db, ws, user)
    if decision_id:
        q = q.where(EvidenceCheck.decision_id == decision_id)
    return list(db.scalars(q.order_by(EvidenceCheck.created_at.desc()).limit(limit)))


def get_for(db: Session, ws: Workspace, user: User, check_id: uuid.UUID) -> EvidenceCheck | None:
    return db.scalar(_visible_q(db, ws, user).where(EvidenceCheck.id == check_id))


def export_rows(db: Session, ws: Workspace) -> list[dict]:
    """Every saved check, for the workspace export (owners only; they see every project)."""
    rows = db.scalars(select(EvidenceCheck).where(EvidenceCheck.workspace_id == ws.id)
                      .order_by(EvidenceCheck.created_at)).all()
    return [{"id": r.id, "claim": r.claim, "decision_id": r.decision_id, "project_ids": r.project_ids,
             "result": r.result, "provider": r.provider, "model": r.model, "created_at": r.created_at} for r in rows]

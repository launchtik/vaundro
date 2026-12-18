"""Questions across projects: one AI answer from the interviews and highlights of several projects in a workspace.

The plan feature "cross_project_ai" (Team and Business on the hosted service; every self-hosted server has it).
Like the per-project Q&A in app/ai/analysis.py, it runs on the workspace's own AI settings (bring your own key;
there are no Vaundro AI credits), and every claim cites an exact quote that is then looked up again.

What goes to the model, in this order, until AI_MAX_INPUT_CHARS is used:
1. Highlights (`[H1]` …): the team's own picked quotes, each with its project, interview and tags. When they don't
   all fit, the ones whose words best match the question go first, taken in turn from each project.
2. Interview passages (`[P1]` …) from whole transcripts, again best match first and one project at a time, so one
   big project can't crowd the others out.

Only projects the asker can see are used (auth.hidden_project_ids): a private project they are not on is never
read, never named and never counted. The answer keeps the list of every project whose material was sent
(`cross_answers.project_ids`) and is shown only to people who can see all of them.

Every answer says what it can't tell: how much of the material was read, quotes that weren't found word for word,
projects nothing was quoted from, and the limits the model names itself. Counts of interviews and participants
come from app/spread.py, so one talkative participant can't look like many, also across projects.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import auth, billing, spread
from app.ai import team
from app.ai.analysis import SYSTEM, Passage, _label, _locate, passages_for
from app.ai.providers import AIError, AIProvider, get_provider
from app.config import get_settings
from app.models import CrossAnswer, Highlight, Project, Transcript, User, Workspace
from app.textmatch import find_span, ms_at_offset

FEATURE = "cross_project_ai"
MAX_QUESTION = 2000
MAX_LIMITATIONS = 6
HIGHLIGHT_SHARE = 0.4  # of the input budget, at most, for highlights; interviews get the rest

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string",
                   "description": "Direct answer. Say which projects each finding comes from. Mark claims with [1], [2] "
                                  "… matching the order of citations."},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"source_id": {"type": "string", "description": "An H or P id from the material"},
                               "quote": {"type": "string"}},
                "required": ["source_id", "quote"],
                "additionalProperties": False,
            },
        },
        "limitations": {
            "type": "array", "items": {"type": "string"},
            "description": "What this material can't tell, in plain sentences without item ids (at most 4)",
        },
    },
    "required": ["answer", "citations", "limitations"],
    "additionalProperties": False,
}

_IDS = re.compile(r"\s*\[(?:[HP]\d{1,5})(?:\s*,\s*[HP]\d{1,5})*\]")


@dataclass
class _Item:
    hid: str
    highlight: Highlight
    project: Project
    transcript: Transcript | None


def visible_projects(db: Session, user: User, ws: Workspace) -> list[Project]:
    """The workspace's projects this person may see, by name."""
    hidden = auth.hidden_project_ids(db, user, [ws.id])
    q = select(Project).where(Project.workspace_id == ws.id)
    if hidden:
        q = q.where(Project.id.notin_(hidden))
    return list(db.scalars(q.order_by(func.lower(Project.name), Project.created_at)))


def allowed(db: Session, ws: Workspace, st=None) -> bool:
    return billing.allows(db, ws, FEATURE, st)


def _round_robin(lists: list[list]) -> list:
    out, i = [], 0
    while any(i < len(x) for x in lists):
        out.extend(x[i] for x in lists if i < len(x))
        i += 1
    return out


_RANK_T = """
    SELECT t.id FROM transcripts t,
           CAST(replace(CAST(plainto_tsquery('english', :q) AS text), '&', '|') AS tsquery) q
     WHERE t.project_id = :pid AND q <> CAST('' AS tsquery) AND t.search @@ q
     ORDER BY ts_rank(t.search, q) DESC, t.created_at
"""
_RANK_H = """
    SELECT h.id FROM highlights h,
           CAST(replace(CAST(plainto_tsquery('english', :q) AS text), '&', '|') AS tsquery) q
     WHERE h.project_id = :pid AND q <> CAST('' AS tsquery) AND h.search @@ q
     ORDER BY ts_rank(h.search, q) DESC, h.created_at DESC
"""


def _ranked(db: Session, sql: str, rows: list, question: str, pid: uuid.UUID, only_matches: bool = False) -> list:
    """``rows`` (one project's) with those matching the question first, best match first; then the rest in their
    order, unless ``only_matches``."""
    by_id = {r.id: r for r in rows}
    first = [by_id[i] for (i,) in db.execute(text(sql), {"q": question, "pid": pid}) if i in by_id]
    if only_matches:
        return first
    seen = {r.id for r in first}
    return first + [r for r in rows if r.id not in seen]


def _highlight_line(item: _Item) -> str:
    header = [f"project: {item.project.name}",
              f"from: {_label(item.transcript)}" if item.transcript else "from: (no transcript)"]
    if item.highlight.tags:
        header.append("tags: " + ", ".join(t.name for t in item.highlight.tags))
    if item.highlight.note:
        header.append("note: " + item.highlight.note.replace("\n", " "))
    return f"[{item.hid}] " + " | ".join(header) + "\n" + item.highlight.text


def _material(db: Session, projects: list[Project], question: str, budget: int,
              pinned: frozenset[uuid.UUID] = frozenset()):
    """What to send: highlights and transcripts within the budget, and the totals, per project. Highlights in
    ``pinned`` (a decision's evidence, say) go first when not everything fits."""
    names = {p.id: p for p in projects}
    pids = list(names)
    transcripts = {p: [] for p in pids}
    for t in db.scalars(select(Transcript).where(Transcript.project_id.in_(pids))
                        .order_by(Transcript.interview_date.nulls_last(), Transcript.created_at)):
        transcripts[t.project_id].append(t)
    highlights = {p: [] for p in pids}
    for h in db.scalars(select(Highlight).where(Highlight.project_id.in_(pids)).order_by(Highlight.created_at.desc())):
        highlights[h.project_id].append(h)
    t_by_id = {t.id: t for ts in transcripts.values() for t in ts}

    def h_cost(h: Highlight) -> int:
        return len(h.text) + len(h.note or "") + 120

    def t_cost(t: Transcript) -> int:
        return int(len(t.body) * 1.15) + 80

    all_h = [h for p in pids for h in highlights[p]]
    if sum(map(h_cost, all_h)) <= budget * HIGHLIGHT_SHARE:
        chosen_h = all_h
    else:
        order = _round_robin([_ranked(db, _RANK_H, highlights[p], question, p) for p in pids])
        order = [h for h in order if h.id in pinned] + [h for h in order if h.id not in pinned]
        chosen_h, used = [], 0
        for h in order:
            if used + h_cost(h) <= budget * HIGHLIGHT_SHARE:
                chosen_h.append(h)
                used += h_cost(h)
    left = budget - sum(map(h_cost, chosen_h))

    all_t = [t for p in pids for t in transcripts[p]]
    if sum(map(t_cost, all_t)) <= left:
        chosen_t = all_t
    else:
        # Only interviews that share words with the question, best first and one project at a time.
        order = _round_robin([_ranked(db, _RANK_T, transcripts[p], question, p, only_matches=True) for p in pids])
        chosen_t, used = [], 0
        for t in order:
            if used + t_cost(t) <= left:
                chosen_t.append(t)
                used += t_cost(t)
    keep = {t.id for t in chosen_t}
    chosen_t = [t for t in all_t if t.id in keep]  # back in project and date order for the prompt

    items = [_Item(f"H{i}", h, names[h.project_id], t_by_id.get(h.transcript_id))
             for i, h in enumerate(sorted(chosen_h, key=lambda h: (pids.index(h.project_id), h.created_at)), 1)]
    per_project = {p: {"interviews_total": len(transcripts[p]), "highlights_total": len(highlights[p]),
                       "interviews_sent": sum(1 for t in chosen_t if t.project_id == p),
                       "highlights_sent": sum(1 for it in items if it.project.id == p)} for p in pids}
    return items, chosen_t, per_project


def left_out_line(projects: list[Project], per_project: dict) -> list[str]:
    """The prompt line that says which projects were read only in part (none when everything fit)."""
    left_out = [p.name for p in projects
                if per_project[p.id]["interviews_sent"] < per_project[p.id]["interviews_total"]
                or per_project[p.id]["highlights_sent"] < per_project[p.id]["highlights_total"]]
    return (["(Not all material fit: only the parts that best match the question are included for: "
             + "; ".join(left_out) + ".)"] if left_out else [])


def material_lines(items: list[_Item], passages: list[Passage], names: dict) -> list[str]:
    """The highlights and interview passages, numbered [H1] … and [P1] …, as the prompt shows them."""
    lines = []
    if items:
        lines.append("<highlights>")
        lines.extend(_highlight_line(it) for it in items)
        lines.append("</highlights>")
    if passages:
        lines.append("<interviews>")
        current = None
        for p in passages:
            if p.transcript.id != current:
                current = p.transcript.id
                lines.append(f"## Project: {names[p.transcript.project_id].name} | Interview: {_label(p.transcript)}")
            lines.append(f"[{p.pid}] {p.speaker or ''}".rstrip())
            lines.append(p.text)
        lines.append("</interviews>")
    return lines


def _prompt(question: str, projects: list[Project], items: list[_Item], passages: list[Passage],
            per_project: dict, names: dict) -> str:
    lines = [
        "TASK: cross-project answer",
        f"QUESTION: {question}",
        "PROJECTS: " + "; ".join(p.name for p in projects),
        "Answer from the highlights and interviews below, which come from several research projects. Cite every "
        "claim with an exact quote from the highlight or passage you name. Say which projects a finding comes from, "
        "and how many participants said it, when that matters; a finding heard in only one project is not a pattern. "
        "If the material does not answer the question, say so and cite nothing. Under limitations, say what this "
        "material can't tell (for example a project with nothing on the question, or very few participants).",
        *left_out_line(projects, per_project),
        *material_lines(items, passages, names),
    ]
    return "\n".join(lines)


def _cite_highlight(it: _Item, quote: str) -> dict:
    """A quote cited from a highlight: it must be in the highlight's text; then find it in the transcript too."""
    h, t = it.highlight, it.transcript
    where = {"verified": False, "start_offset": None, "end_offset": None, "start_ms": None}
    if find_span(h.text, quote) is not None:
        where["verified"] = True
        if t is not None:
            s0, e0 = h.start_offset or 0, h.end_offset or len(t.body)
            span = find_span(t.body[s0:e0], quote) if 0 <= s0 < e0 <= len(t.body) else None
            span = (s0 + span[0], s0 + span[1]) if span else find_span(t.body, quote)
            if span:
                where.update(start_offset=span[0], end_offset=span[1], start_ms=ms_at_offset(t.segments, span[0]))
    return {"highlight_id": str(h.id), **_source(it.project, t), **where}


def _source(project: Project | None, t: Transcript | None) -> dict:
    return {"project_id": str(project.id) if project else None, "project_name": project.name if project else None,
            "transcript_id": str(t.id) if t else None, "transcript_title": t.title if t else None,
            "participant": t.participant if t else None}


def _clean(s: str, limit: int) -> str:
    return " ".join(_IDS.sub("", s or "").split())[:limit]


class Checker:
    """Looks up a quote the model cited, by the H or P id it gave, in what was sent (shared with app/ai/evidence.py).

    The result names the project, interview and participant, and says whether the quote was found word for word.
    A wrong id (smaller models mix them up) doesn't make a real quote false: it is then looked for in everything
    that was sent. Never the other way round: a quote found nowhere stays unverified."""

    def __init__(self, items: list[_Item], passages: list[Passage], transcripts: list[Transcript], names: dict):
        self.items, self.transcripts, self.names = items, transcripts, names
        self.h_by_id = {it.hid: it for it in items}
        self.p_by_id = {p.pid: p for p in passages}

    def cite(self, source_id: str, quote: str) -> dict:
        sid = source_id.strip("[] ")
        cite: dict | None = None
        if sid in self.h_by_id:
            cite = {"kind": "highlight", **_cite_highlight(self.h_by_id[sid], quote)}
        elif sid in self.p_by_id:
            p = self.p_by_id[sid]
            cite = {"kind": "passage", **_source(self.names[p.transcript.project_id], p.transcript),
                    **_locate(quote, p, None)}
        if cite is None or not cite["verified"]:
            found = next(({"kind": "highlight", **_cite_highlight(it, quote)} for it in self.items
                          if quote and find_span(it.highlight.text, quote) is not None), None)
            if found is None and quote:
                for t in self.transcripts:
                    w = _locate(quote, None, t)
                    if w["verified"]:
                        found = {"kind": "passage", **_source(self.names[t.project_id], t), **w}
                        break
            cite = found or cite or {"kind": "unknown", **_source(None, None), "verified": False,
                                     "start_offset": None, "end_offset": None, "start_ms": None}
        return cite


def ask(db: Session, ws: Workspace, user: User, question: str, project_ids: list[uuid.UUID] | None = None,
        provider: AIProvider | None = None, st=None) -> CrossAnswer:
    """Ask ``question`` across ``project_ids`` (default: every project ``user`` can see) and save the answer.
    The caller checks the editor role; this checks the plan and which projects the person may see."""
    billing.require(db, ws, FEATURE, st)
    question = (question or "").strip()
    if not question:
        raise AIError("Ask a question.", 422)
    if len(question) > MAX_QUESTION:
        raise AIError("Keep the question under 2,000 characters.", 422)
    visible = visible_projects(db, user, ws)
    if project_ids:
        wanted = set(project_ids)
        projects = [p for p in visible if p.id in wanted]
        if len(projects) != len(wanted):
            # A project that isn't here, or that this person can't see, is answered as if it doesn't exist.
            raise AIError("One of the chosen projects wasn't found. Reload the page and choose again.", 404)
    else:
        projects = visible
    if len(projects) < 2:
        raise AIError("Choose at least two projects. To ask one project, use AI analysis on its page.", 422)

    provider = provider or get_provider(db, ws.id)
    names = {p.id: p for p in projects}
    items, transcripts, per_project = _material(db, projects, question, get_settings().ai_max_input_chars - 5000)
    passages = passages_for(transcripts)
    if not items and not passages:
        total = sum(v["interviews_total"] + v["highlights_total"] for v in per_project.values())
        raise AIError("These projects have no interviews or highlights yet." if total == 0 else
                      "Nothing in these projects mentions the words in this question, and they are too large to "
                      "read in full. Try other words.", 422)
    data = provider.generate_json(system=team.system_for(db, ws.id, SYSTEM), prompt=_prompt(question, projects, items, passages, per_project, names),
                                  schema=ANSWER_SCHEMA)

    check = Checker(items, passages, transcripts, names)
    citations = []
    for i, c in enumerate(data.get("citations", []) or [], 1):
        quote = str(c.get("quote", "")).strip()
        cite = check.cite(str(c.get("source_id", "")), quote)
        citations.append({"n": i, "quote": quote, **cite})

    answer = re.sub(r"\[(\d{1,3})\]", lambda m: m.group(0) if 1 <= int(m.group(1)) <= len(citations) else "",
                    _IDS.sub("", str(data.get("answer", "")))).strip()
    limitations = [x for x in (_clean(str(s), 400) for s in (data.get("limitations") or [])[:MAX_LIMITATIONS]) if x]

    verified = [c for c in citations if c["verified"]]
    proj_rows = []
    for p in projects:
        mine = [c for c in verified if c.get("project_id") == str(p.id)]
        s = spread.from_interviews([(c["transcript_id"], c["participant"]) for c in mine if c["transcript_id"]])
        proj_rows.append({"id": str(p.id), "name": p.name, "quotes": len(mine), "interviews": s.interviews,
                          "participants": s.participants, **per_project[p.id]})
    totals = {k: sum(v[k] for v in per_project.values())
              for k in ("interviews_sent", "interviews_total", "highlights_sent", "highlights_total")}
    result = {"question": question, "answer": answer, "citations": citations, "limitations": limitations,
              "projects": proj_rows, "scope": totals}
    if unverified := sum(1 for c in citations if not c["verified"]):
        result["unverified"] = unverified
    row = CrossAnswer(workspace_id=ws.id, asked_by=user.id, question=question, project_ids=[p.id for p in projects],
                      result=result, provider=provider.name, model=provider.model)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def answers_for(db: Session, ws: Workspace, user: User, limit: int = 20) -> list[CrossAnswer]:
    """Saved answers this person may read, newest first: only those whose every project they can see."""
    hidden = auth.hidden_project_ids(db, user, [ws.id])
    q = select(CrossAnswer).where(CrossAnswer.workspace_id == ws.id)
    if hidden:
        q = q.where(~CrossAnswer.project_ids.overlap(hidden))
    return list(db.scalars(q.order_by(CrossAnswer.created_at.desc()).limit(limit)))


def answer_spread(answer: CrossAnswer) -> spread.Spread:
    """Interviews and participants behind an answer's verified quotes, across all its projects."""
    cites = [c for c in answer.result.get("citations", []) if c.get("verified")]
    return spread.from_interviews([(c.get("transcript_id"), c.get("participant")) for c in cites
                                   if c.get("transcript_id")],
                                  highlights=sum(1 for c in cites if c.get("kind") == "highlight"),
                                  unlinked=sum(1 for c in cites if c.get("kind") == "highlight"
                                               and not c.get("transcript_id")))


def export_rows(db: Session, ws: Workspace) -> list[dict]:
    """Every saved answer, for the workspace export (owners only; they see every project)."""
    rows = db.scalars(select(CrossAnswer).where(CrossAnswer.workspace_id == ws.id)
                      .order_by(CrossAnswer.created_at)).all()
    return [{"id": r.id, "question": r.question, "project_ids": r.project_ids, "result": r.result,
             "provider": r.provider, "model": r.model, "created_at": r.created_at} for r in rows]

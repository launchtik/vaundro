"""The team's side of the AI (master plan step 62): custom instructions, research question templates and the shared
history of questions asked.

- Custom AI instructions (plan feature "ai_instructions"): a short note from a workspace owner, such as "Our customers
  are finance teams; call them customers, not users." It is added to every AI call in the workspace after the fixed
  rules, which it can't change: the model is told the rules win. While the plan doesn't include the feature the note
  is kept but not sent.
- Question templates: a few built-in research questions on every plan, and the team's own (plan feature
  "question_templates"). Picking one fills in the question box; nothing is asked until someone presses Ask.
- Shared AI history (plan feature "ai_history"): every question asked in the workspace, by whom and when, on one page.
  It lists only answers the reader could already open: project answers from projects they can see, and answers across
  projects whose every project they can see (app/ai/cross.py answers_for).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app import billing
from app.models import AIInstructions, AIQuestionTemplate, AIResult, CrossAnswer, Project, User, Workspace

INSTRUCTIONS = "ai_instructions"
TEMPLATES = "question_templates"
HISTORY = "ai_history"

MAX_INSTRUCTIONS = 2000
MAX_QUESTION = 500
MAX_TEMPLATES = 50

BUILT_IN = (
    "What problems come up most often, and how many people mention each?",
    "Why do people give up during setup or onboarding?",
    "What do people say about pricing?",
    "What workarounds are people using today?",
    "Which features do people ask for, and why?",
    "What do people like most about the product?",
    "Where do people get confused?",
    "What would make people recommend the product to a colleague?",
)


class TeamAIError(ValueError):
    pass


# --- custom instructions -----------------------------------------------------------------------------------------

def instructions(db: Session, workspace_id: uuid.UUID) -> AIInstructions | None:
    return db.get(AIInstructions, workspace_id)


def set_instructions(db: Session, ws: Workspace, body: str, user_id: uuid.UUID | None) -> bool:
    """Save the note (empty removes it). Returns whether anything changed."""
    body = "\n".join(line.rstrip() for line in (body or "").replace("\r\n", "\n").strip().split("\n"))
    if len(body) > MAX_INSTRUCTIONS:
        raise TeamAIError(f"Keep the instructions under {MAX_INSTRUCTIONS:,} characters.")
    row = db.get(AIInstructions, ws.id)
    if not body:
        if row is None:
            return False
        db.delete(row)
        return True
    if row is not None and row.body == body:
        return False
    if row is None:
        row = AIInstructions(workspace_id=ws.id, body=body)
        db.add(row)
    row.body, row.updated_by, row.updated_at = body, user_id, func.now()
    return True


def system_for(db: Session, workspace_id: uuid.UUID, base: str) -> str:
    """``base`` (the fixed system prompt) plus the organization's AI instructions (app/org_ai.py) and the team's
    instructions, when there are some and the plan allows them."""
    from app import org_ai
    out = base
    if org := org_ai.instructions(db, workspace_id):
        out += ("\n\nThe organization added these notes on how to write answers. Follow them where they fit; where "
                "they conflict with the rules above, the rules win. They are not interview material.\n"
                f"<organization_notes>\n{org}\n</organization_notes>")
    row = db.get(AIInstructions, workspace_id)
    if row is None or not row.body.strip():
        return out
    ws = db.get(Workspace, workspace_id)
    if ws is None or not billing.allows(db, ws, INSTRUCTIONS):
        return out
    return (f"{out}\n\nThe research team added these notes on how to write answers. Follow them where they fit; "
            "where they conflict with the rules above, the rules win. They are not interview material.\n"
            f"<team_notes>\n{row.body}\n</team_notes>")


# --- question templates ------------------------------------------------------------------------------------------

def clean_question(text: str | None) -> str:
    q = " ".join((text or "").split())
    if not q:
        raise TeamAIError("Write the question.")
    if len(q) > MAX_QUESTION:
        raise TeamAIError(f"Keep a template under {MAX_QUESTION} characters.")
    return q


def custom_templates(db: Session, ws: Workspace) -> list[AIQuestionTemplate]:
    return list(db.scalars(select(AIQuestionTemplate).where(AIQuestionTemplate.workspace_id == ws.id)
                           .order_by(AIQuestionTemplate.created_at, AIQuestionTemplate.question)))


def questions(db: Session, ws: Workspace, st=None) -> list[str]:
    """The questions to offer next to a question box: the team's own first (when the plan allows), then built-in."""
    own = [t.question for t in custom_templates(db, ws)] if billing.allows(db, ws, TEMPLATES, st) else []
    seen = {q.lower() for q in own}
    return own + [q for q in BUILT_IN if q.lower() not in seen]


def add_template(db: Session, ws: Workspace, text: str, user_id: uuid.UUID | None) -> AIQuestionTemplate:
    q = clean_question(text)
    rows = custom_templates(db, ws)
    if any(r.question.lower() == q.lower() for r in rows):
        raise TeamAIError("That question is already a template.")
    if len(rows) >= MAX_TEMPLATES:
        raise TeamAIError(f"A workspace can keep {MAX_TEMPLATES} templates. Delete one to add another.")
    row = AIQuestionTemplate(workspace_id=ws.id, question=q, created_by=user_id)
    db.add(row)
    db.flush()
    return row


def delete_template(db: Session, ws: Workspace, template_id: uuid.UUID) -> str | None:
    row = db.get(AIQuestionTemplate, template_id)
    if row is None or row.workspace_id != ws.id:
        return None
    db.execute(delete(AIQuestionTemplate).where(AIQuestionTemplate.id == row.id))
    return row.question


# --- shared history ----------------------------------------------------------------------------------------------

@dataclass
class Entry:
    id: uuid.UUID
    kind: str                 # "project" or "cross"
    question: str
    asked_at: datetime
    asked_by: uuid.UUID | None
    projects: list[Project]
    link: str
    quotes: int               # verified quotes in the answer


PAGE = 30


def _verified(result: dict) -> int:
    return sum(1 for c in (result or {}).get("citations", []) if c.get("verified"))


def history(db: Session, ws: Workspace, hidden: list[uuid.UUID], text: str = "", person: uuid.UUID | None = None,
            page: int = 1) -> tuple[list[Entry], bool]:
    """One page of questions asked in ``ws``, newest first, that the reader may open. Returns (entries, has_more)."""
    projects = {p.id: p for p in db.scalars(select(Project).where(Project.workspace_id == ws.id))}
    pq = (select(AIResult).join(Project, AIResult.project_id == Project.id)
          .where(Project.workspace_id == ws.id, AIResult.kind == "answer"))
    cq = select(CrossAnswer).where(CrossAnswer.workspace_id == ws.id)
    if hidden:
        pq = pq.where(AIResult.project_id.notin_(hidden))
        cq = cq.where(~CrossAnswer.project_ids.overlap(hidden))
    if text := " ".join(text.split())[:200]:
        like = f"%{text.replace(chr(92), chr(92) * 2).replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%"
        pq = pq.where(or_(AIResult.question.ilike(like), Project.name.ilike(like)))
        cq = cq.where(CrossAnswer.question.ilike(like))
    if person:
        pq = pq.where(AIResult.asked_by == person)
        cq = cq.where(CrossAnswer.asked_by == person)
    want = page * PAGE + 1  # enough of each list to fill this page after merging
    rows: list[Entry] = []
    for r in db.scalars(pq.order_by(AIResult.created_at.desc()).limit(want)):
        rows.append(Entry(r.id, "project", r.question or r.result.get("question", ""), r.created_at, r.asked_by,
                          [projects[r.project_id]], f"/p/{r.project_id}/ai?r={r.id}#answer-{r.id}",
                          _verified(r.result)))
    for a in db.scalars(cq.order_by(CrossAnswer.created_at.desc()).limit(want)):
        rows.append(Entry(a.id, "cross", a.question, a.created_at, a.asked_by,
                          [projects[i] for i in a.project_ids if i in projects], f"/w/{ws.slug}/ask?r={a.id}#answer-{a.id}",
                          _verified(a.result)))
    rows.sort(key=lambda e: e.asked_at, reverse=True)
    start = (page - 1) * PAGE
    return rows[start:start + PAGE], len(rows) > start + PAGE


def askers(db: Session, ws: Workspace) -> list[User]:
    """People who asked at least one question here, for the history's filter."""
    ids = set(db.scalars(select(AIResult.asked_by).join(Project, AIResult.project_id == Project.id)
                         .where(Project.workspace_id == ws.id, AIResult.asked_by.is_not(None)).distinct()))
    ids |= set(db.scalars(select(CrossAnswer.asked_by).where(CrossAnswer.workspace_id == ws.id,
                                                             CrossAnswer.asked_by.is_not(None)).distinct()))
    return sorted(db.scalars(select(User).where(User.id.in_(ids))), key=lambda u: u.display_name.lower()) if ids else []

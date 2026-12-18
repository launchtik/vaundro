"""Organization AI governance and AI usage for Business plans (master plan step 79, docs/organization.md).

The payer and organization admins of a Business subscription (app/org.py) set which AI providers and AI servers its
workspaces may use and instructions every AI answer gets. ``ai/settings.save`` refuses settings outside the policy;
``ai/team.system_for`` adds the instructions. Usage counts the AI results the workspaces already keep, no new tracking.
"""
import uuid
from datetime import datetime

from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from app import billing
from app.ai.endpoints import host_of
from app.models import (AIResult, BillingSubscription, CrossAnswer, EvidenceCheck, OrgAIPolicy, Project,
                        TagSuggestionRun, Workspace)

FEATURE = "ai_governance"
PROVIDERS = {"anthropic": "Anthropic", "openai": "OpenAI or an OpenAI-compatible server", "azure": "Azure OpenAI"}
MAX_INSTRUCTIONS = 4000
KINDS = {"themes": "Themes", "summary": "Summaries", "answer": "Answers", "cross": "Cross-project answers",
         "evidence": "Evidence checks", "tags": "Tag suggestions"}


class PolicyError(ValueError):
    pass


def policy(db: Session, sub: BillingSubscription) -> OrgAIPolicy:
    return db.get(OrgAIPolicy, sub.id) or OrgAIPolicy(billing_subscription_id=sub.id, providers=list(PROVIDERS),
                                                       servers="", instructions="")


def servers(p: OrgAIPolicy) -> list[str]:
    return [h for h in (p.servers or "").split() if h]


def save(db: Session, sub: BillingSubscription, user, providers: list[str], servers_text: str,
         instructions: str) -> list[str]:
    """Save the policy; returns what changed, for the activity log."""
    chosen = [p for p in PROVIDERS if p in providers]
    if not chosen:
        raise PolicyError("Allow at least one AI provider.")
    hosts = []
    for h in (servers_text or "").replace(",", " ").split():
        h = h.strip().lower()
        h = host_of(h) if "://" in h else h.split("/")[0]
        if h and h not in hosts:
            hosts.append(h)
    instructions = (instructions or "").strip()
    if len(instructions) > MAX_INSTRUCTIONS:
        raise PolicyError(f"Keep the instructions under {MAX_INSTRUCTIONS} characters.")
    row = policy(db, sub)
    changes = []
    if list(row.providers or []) != chosen:
        changes.append("providers: " + ", ".join(chosen))
    if servers(row) != hosts:
        changes.append("servers: " + (", ".join(hosts) or "any"))
    if (row.instructions or "") != instructions:
        changes.append("instructions")
    row.providers, row.servers, row.instructions = chosen, "\n".join(hosts), instructions
    row.updated_by, row.updated_at = user.id, billing.now()
    db.add(row)
    return changes


def for_workspace(db: Session, ws: Workspace) -> OrgAIPolicy | None:
    """The policy that governs ``ws``: its Business subscription's, while the plan covers it and allows governance."""
    if ws.billing_subscription_id is None or not billing.allows(db, ws, FEATURE):
        return None
    row = db.get(OrgAIPolicy, ws.billing_subscription_id)
    if row is None:
        return None
    sub = db.get(BillingSubscription, ws.billing_subscription_id)
    return row if sub is not None and ws.id in billing.covered_workspace_ids(db, sub) else None


def check(db: Session, workspace_id: uuid.UUID, provider: str, url: str | None) -> str | None:
    """Why the organization doesn't allow these AI settings, or None."""
    ws = db.get(Workspace, workspace_id)
    p = for_workspace(db, ws) if ws else None
    if p is None:
        return None
    if provider not in (p.providers or []):
        allowed = ", ".join(p.providers or []) or "none"
        return f"Your organization doesn't allow {provider} here. Allowed providers: {allowed}."
    hosts = servers(p)
    if url and hosts and host_of(url).lower() not in hosts:
        return f"Your organization doesn't allow the AI server {host_of(url)}. Allowed servers: {', '.join(hosts)}."
    return None


def instructions(db: Session, workspace_id: uuid.UUID) -> str:
    ws = db.get(Workspace, workspace_id)
    p = for_workspace(db, ws) if ws else None
    return (p.instructions or "").strip() if p else ""


def month_start(now: datetime | None = None) -> datetime:
    now = now or billing.now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def usage(db: Session, workspace_ids: list[uuid.UUID], since: datetime) -> dict[uuid.UUID, dict[str, int]]:
    """AI calls per workspace since ``since``, by kind (KINDS), counted from the results tables."""
    out = {w: dict.fromkeys(KINDS, 0) for w in workspace_ids}
    if not workspace_ids:
        return out

    def add(rows):
        for w, kind, n in rows:
            out[w][kind] += n

    add(db.execute(select(Project.workspace_id, AIResult.kind, func.count()).select_from(AIResult)
                   .join(Project, Project.id == AIResult.project_id)
                   .where(Project.workspace_id.in_(workspace_ids), AIResult.created_at >= since,
                          AIResult.kind.in_(["themes", "summary", "answer"]))
                   .group_by(Project.workspace_id, AIResult.kind)))
    for model, kind in ((CrossAnswer, "cross"), (EvidenceCheck, "evidence")):
        add(db.execute(select(model.workspace_id, literal(kind), func.count())
                       .where(model.workspace_id.in_(workspace_ids), model.created_at >= since)
                       .group_by(model.workspace_id)))
    add(db.execute(select(Project.workspace_id, literal("tags"), func.count())
                   .select_from(TagSuggestionRun).join(Project, Project.id == TagSuggestionRun.project_id)
                   .where(Project.workspace_id.in_(workspace_ids), TagSuggestionRun.created_at >= since,
                          TagSuggestionRun.status.in_(["running", "done", "failed"]))
                   .group_by(Project.workspace_id)))
    return out

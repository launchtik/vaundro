"""Organization templates for Business plans (master plan step 76, docs/organization.md#templates).

The payer of a Business subscription or one of its organization admins (app/org.py) saves a covered workspace's set-up
as a template: its workspace-wide tags, its own research question templates (app/ai/team.py) and its workspace-wide
report templates (app/report_templates.py). They then add it to any covered workspace, or to a new project in one.

Saving reads only what any member of that workspace sees on every page, so it needs the saver to be a member of it;
project tags and project-only report templates (which may come from a private project) are never taken. Applying adds
what's missing and never deletes, renames or changes what the workspace already has, so applying twice changes
nothing. Plan feature ``org_templates``.
"""
import uuid

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, auth, billing, org, report_templates
from app.ai import team
from app.models import (AIQuestionTemplate, BillingSubscription, OrgTemplate, Project, ReportTemplate, Tag, User,
                        Workspace)

FEATURE = "org_templates"
NAME_MAX = 120
DESCRIPTION_MAX = 500
MAX_PER_ORG = 50


def available(sub: BillingSubscription) -> bool:
    return FEATURE in billing.PLANS[sub.plan].features


def get(db: Session, user: User, sub_id: uuid.UUID) -> BillingSubscription:
    """The subscription, if ``user`` manages it (app/org.py) and its plan has templates; otherwise 404."""
    sub = org.get(db, user, sub_id)
    if not available(sub):
        raise HTTPException(404, "not found")
    return sub


def for_org(db: Session, sub: BillingSubscription) -> list[OrgTemplate]:
    return list(db.scalars(select(OrgTemplate).where(OrgTemplate.billing_subscription_id == sub.id)
                           .order_by(func.lower(OrgTemplate.name), OrgTemplate.created_at)))


def _template(db: Session, sub: BillingSubscription, tid: uuid.UUID) -> OrgTemplate:
    t = db.get(OrgTemplate, tid)
    if t is None or t.billing_subscription_id != sub.id:
        raise HTTPException(404, "template not found")
    return t


def save(db: Session, request: Request, actor: User, sub: BillingSubscription, ws_id: uuid.UUID, name: str,
         description: str = "") -> str:
    """Save ``ws_id``'s set-up as a template. Returns the line to show. The caller commits."""
    ws = org._covered(db, sub, ws_id)
    if auth.role_in(db, actor, ws.id) is None:
        return f"Only members of {ws.name} can save its set-up. Join it first, or ask one of its owners."
    name = " ".join((name or "").split())
    description = " ".join((description or "").split())
    if not name:
        return "Give the template a name."
    if len(name) > NAME_MAX or len(description) > DESCRIPTION_MAX:
        return f"Keep the name under {NAME_MAX} characters and the description under {DESCRIPTION_MAX}."
    if len(for_org(db, sub)) >= MAX_PER_ORG:
        return f"An organization can keep up to {MAX_PER_ORG} templates. Delete one first."
    tags = [{"name": t.name, "color": t.color, "description": t.description} for t in db.scalars(
        select(Tag).where(Tag.workspace_id == ws.id, Tag.project_id.is_(None)).order_by(func.lower(Tag.name)))]
    questions = [q.question for q in team.custom_templates(db, ws)]
    reports = [{"name": r.name, "description": r.description, "sections": r.sections, "findings": r.findings}
               for r in db.scalars(select(ReportTemplate).where(
                   ReportTemplate.workspace_id == ws.id, ReportTemplate.project_id.is_(None))
                   .order_by(ReportTemplate.created_at))]
    db.add(OrgTemplate(billing_subscription_id=sub.id, name=name, description=description, tags=tags,
                       questions=questions, report_templates=reports, created_by=actor.id))
    for w in org.workspaces(db, sub):
        audit.record(db, "org_template.saved", request=request, actor=actor, workspace_id=w.id, target=name,
                     source=ws.name, via="organization admin")
    return (f"Saved {name} from {ws.name}: {len(tags)} tags, {len(questions)} questions, "
            f"{len(reports)} report templates.")


def apply(db: Session, request: Request, actor: User, sub: BillingSubscription, tid: uuid.UUID, ws_id: uuid.UUID,
          project_name: str = "") -> str:
    """Add what's missing from the template to a covered workspace, or to a new project in it (``project_name``).
    Returns the line to show. The caller commits."""
    t = _template(db, sub, tid)
    ws = org._covered(db, sub, ws_id)
    auth.lock_workspace(db, ws.id)
    project = None
    if project_name := " ".join((project_name or "").split()):
        project = Project(workspace_id=ws.id, name=project_name[:200])
        db.add(project)
        db.flush()
    scope = project.id if project else None

    # Tags: a name already used workspace-wide, or in the new project, is skipped (names compare case-insensitively).
    have = {n.lower() for n in db.scalars(select(Tag.name).where(
        Tag.workspace_id == ws.id, Tag.project_id.is_(None) | (Tag.project_id == scope)))}
    tags = 0
    for tag in t.tags:
        if tag["name"].lower() not in have:
            db.add(Tag(workspace_id=ws.id, project_id=scope, name=tag["name"], color=tag.get("color"),
                       description=tag.get("description")))
            have.add(tag["name"].lower())
            tags += 1

    # Question templates are workspace-wide (they have no project scope).
    own = team.custom_templates(db, ws)
    asked = {r.question.lower() for r in own}
    room = team.MAX_TEMPLATES - len(own)
    questions = full = 0
    for q in t.questions:
        if q.lower() in asked:
            continue
        if questions >= room:
            full += 1
            continue
        db.add(AIQuestionTemplate(workspace_id=ws.id, question=q, created_by=actor.id))
        asked.add(q.lower())
        questions += 1

    # Report templates: skipped when the workspace (or the new project) already has one by that name.
    existing = db.scalars(select(ReportTemplate).where(
        ReportTemplate.workspace_id == ws.id,
        ReportTemplate.project_id.is_(None) | (ReportTemplate.project_id == scope))).all()
    named = {r.name.lower() for r in existing}
    room = report_templates.MAX_PER_WORKSPACE - db.scalar(
        select(func.count()).select_from(ReportTemplate).where(ReportTemplate.workspace_id == ws.id))
    reports = 0
    for r in t.report_templates:
        if r["name"].lower() in named:
            continue
        if reports >= room:
            full += 1
            continue
        db.add(ReportTemplate(workspace_id=ws.id, project_id=scope, name=r["name"],
                              description=r.get("description") or "", sections=r.get("sections") or {},
                              findings=r.get("findings") or [], created_by=actor.id))
        named.add(r["name"].lower())
        reports += 1

    audit.record(db, "org_template.applied", request=request, actor=actor, workspace_id=ws.id, target=t.name,
                 project=project.name if project else None, tags=tags, questions=questions,
                 report_templates=reports, via="organization admin")
    where = f"the new project {project.name} in {ws.name}" if project else ws.name
    line = (f"Added to {where}: {tags} tags, {questions} questions, {reports} report templates. "
            "Nothing was changed or removed." if tags or questions or reports
            else f"{where} already has everything in {t.name}.")
    if full:
        line += f" {full} left out: {ws.name} is at its limit for question or report templates."
    return line


def delete(db: Session, request: Request, actor: User, sub: BillingSubscription, tid: uuid.UUID) -> str:
    t = _template(db, sub, tid)
    for w in org.workspaces(db, sub):
        audit.record(db, "org_template.deleted", request=request, actor=actor, workspace_id=w.id, target=t.name,
                     via="organization admin")
    db.delete(t)
    return f"Deleted {t.name}. Workspaces keep what it added."

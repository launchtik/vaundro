"""Report templates (master plan step 42): a report can start from a template's sections and findings.

Built-in templates are here, for every plan. A workspace's own templates (``report_templates``) are the plan
feature "report_templates" (Team and Business; every self-hosted install): an editor saves one from a report
(its sections and its findings' titles and text, never its quotes). A template is for the whole workspace, or
only for the project it came from; one saved from a private project's report always stays in that project, so its
words are seen only by the people who could already see them.

Without the feature, a workspace's templates are still listed and can be deleted, but not used or added to.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import billing, reports
from app.models import Project, Report, ReportFinding, ReportTemplate, Workspace

FEATURE = "report_templates"
NAME_MAX = 120
DESCRIPTION_MAX = 500
MAX_PER_WORKSPACE = 100


class TemplateError(ValueError):
    """Something that can't be done; the message says why in plain words."""


@dataclass(frozen=True)
class BuiltIn:
    key: str
    name: str
    description: str
    sections: dict = field(default_factory=dict)
    findings: tuple = ()


BUILT_IN: dict[str, BuiltIn] = {b.key: b for b in (
    BuiltIn("interview-study", "Interview study",
            "Objectives, who you spoke to and what the interviews can't tell you.",
            {"objectives": "What we wanted to learn:\n- \n\nWho we spoke to, and how we found them:\n- ",
             "limitations": "Who we didn't hear from:\n- \n\nHow many interviews, and how they were run:\n- ",
             "recommendations": "What we suggest, starting with the finding it rests on:\n1. "}),
    BuiltIn("usability-test", "Usability test",
            "Tasks tested, what success looked like, and where people got stuck.",
            {"objectives": "Tasks we asked people to do:\n1. \n2. \n3. \n\nWhat counted as done:\n- ",
             "limitations": "Prototype or live product:\nNumber of sessions, and moderated or not:\n",
             "recommendations": "Fixes, most harmful problem first:\n1. "},
            ({"title": "Where people got stuck", "body": ""},
             {"title": "What worked without help", "body": ""})),
    BuiltIn("discovery", "Problem discovery",
            "Whether a problem is real, who has it, and what would prove the idea wrong.",
            {"objectives": "The problem we think exists:\n\nWho we think has it:\n\nWhat would prove us wrong:\n",
             "recommendations": "Build, don't build, or learn more, and why:\n"}),
    BuiltIn("win-loss", "Win and loss review",
            "Why deals were won or lost, from the buyers' own words.",
            {"objectives": "Deals reviewed (won and lost):\n- \n\nWho we spoke to on the buyer's side:\n- ",
             "limitations": "Deals we couldn't get an interview for:\n- ",
             "recommendations": "Changes to the product, pricing or sales process:\n1. "},
            ({"title": "Why buyers chose us", "body": ""},
             {"title": "Why buyers chose someone else", "body": ""})),
)}


@dataclass
class Choice:
    """A template as the report list offers it."""
    key: str            # a built-in key, or the id of a workspace template
    name: str
    description: str
    own: bool           # a workspace template
    project_only: bool = False
    template: ReportTemplate | None = None


def allowed(db: Session, ws: Workspace, st: billing.PlanState | None = None) -> bool:
    return billing.allows(db, ws, FEATURE, st)


def own_for(db: Session, ws: Workspace, project: Project) -> list[ReportTemplate]:
    """The workspace's templates that can be seen from ``project``: the whole workspace's and this project's."""
    return list(db.scalars(select(ReportTemplate).where(
        ReportTemplate.workspace_id == ws.id,
        or_(ReportTemplate.project_id.is_(None), ReportTemplate.project_id == project.id))
        .order_by(func.lower(ReportTemplate.name), ReportTemplate.created_at)))


def choices(db: Session, ws: Workspace, project: Project, st: billing.PlanState | None = None) -> list[Choice]:
    out = [Choice(b.key, b.name, b.description, False) for b in BUILT_IN.values()]
    if allowed(db, ws, st):
        out += [Choice(str(t.id), t.name, t.description, True, t.project_id is not None, t)
                for t in own_for(db, ws, project)]
    return out


def _own(db: Session, ws: Workspace, project: Project, key: str) -> ReportTemplate | None:
    try:
        tid = uuid.UUID(key)
    except ValueError:
        return None
    t = db.get(ReportTemplate, tid)
    if t is None or t.workspace_id != ws.id or (t.project_id is not None and t.project_id != project.id):
        return None
    return t


def start(db: Session, ws: Workspace, project: Project, user_id, title: str, key: str,
          st: billing.PlanState | None = None) -> Report:
    """A new report from a template (``key`` empty or "blank": an empty report). The caller commits."""
    key = (key or "").strip()
    sections: dict = {}
    findings: list = []
    if key and key != "blank":
        if key in BUILT_IN:
            b = BUILT_IN[key]
            sections, findings = dict(b.sections), list(b.findings)
        else:
            t = _own(db, ws, project, key)
            if t is None:
                raise TemplateError("That template isn't there any more. Pick another.")
            if not allowed(db, ws, st):
                billing.require(db, ws, FEATURE, st)
            sections, findings = dict(t.sections or {}), list(t.findings or [])
    r = reports.create(db, project, user_id, title)
    for name in reports.SECTIONS:
        if sections.get(name):
            setattr(r, name, str(sections[name])[:reports.SECTION_MAX])
    for f in findings[:reports.MAX_FINDINGS]:
        if str(f.get("title") or "").strip():
            reports.add_finding(db, r, str(f["title"])[:reports.FINDING_TITLE_MAX],
                                str(f.get("body") or "")[:reports.FINDING_BODY_MAX], user_id)
    db.flush()
    return r


def save_from(db: Session, ws: Workspace, project: Project, report: Report, user_id, name: str,
              description: str = "", whole_workspace: bool = False, st: billing.PlanState | None = None
              ) -> ReportTemplate:
    """Save a report's sections and findings (no quotes) as a template. The caller commits."""
    billing.require(db, ws, FEATURE, st)
    name = " ".join((name or "").split())
    if not name:
        raise TemplateError("Give the template a name.")
    if len(name) > NAME_MAX:
        raise TemplateError(f"Keep the name under {NAME_MAX} characters.")
    description = " ".join((description or "").split())
    if len(description) > DESCRIPTION_MAX:
        raise TemplateError(f"Keep the description under {DESCRIPTION_MAX} characters.")
    n = db.scalar(select(func.count()).select_from(ReportTemplate).where(ReportTemplate.workspace_id == ws.id)) or 0
    if n >= MAX_PER_WORKSPACE:
        raise TemplateError(f"A workspace can keep up to {MAX_PER_WORKSPACE} templates. Delete one first.")
    findings = [{"title": f.title, "body": f.body} for f in db.scalars(
        select(ReportFinding).where(ReportFinding.report_id == report.id).order_by(ReportFinding.position))]
    t = ReportTemplate(workspace_id=ws.id, project_id=None if whole_workspace and not project.private else project.id,
                       name=name, description=description, created_by=user_id, findings=findings,
                       sections={s: getattr(report, s) for s in reports.SECTIONS if getattr(report, s)})
    db.add(t)
    db.flush()
    return t


def delete(db: Session, ws: Workspace, project: Project, key: str) -> ReportTemplate:
    t = _own(db, ws, project, key)
    if t is None:
        raise LookupError("template")
    db.delete(t)
    return t


def export_rows(db: Session, ws_id: uuid.UUID) -> list[dict]:
    """The workspace's templates for the export (app/export.py)."""
    return [{"id": t.id, "project_id": t.project_id, "name": t.name, "description": t.description,
             "sections": t.sections, "findings": t.findings, "created_at": t.created_at}
            for t in db.scalars(select(ReportTemplate).where(ReportTemplate.workspace_id == ws_id)
                                .order_by(ReportTemplate.created_at))]

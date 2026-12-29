"""Pages for research reports (app/reports.py) and their downloads: PDF (app/report_pdf.py) and Markdown
(app/report_md.py). Also the "Copy with source" text that highlight cards and report quotes put on the clipboard.

Same access rules as the rest of a project: anyone who can see the project reads its reports and downloads them;
editors build and change them. Several editors can work on a report at once: the edit forms carry a fingerprint of
each field as it was when the form opened, and a save that meets someone else's change shows both versions instead
of overwriting either (app/reports.py ``save``). Templates: app/report_templates.py. Links for people outside the
workspace: app/share_web.py.
"""
import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.attributes import set_committed_value

from app import (audit, auth, comments, comments_web, decisions, recycle_bin, report_branding, report_md, report_pdf,
                 report_review, report_shares, report_templates, reports, services, spread, usage, webhooks)
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import Highlight, IntegrationSetting, Project, Report, Tag, User, WebhookEndpoint
from app.web import (WebUser, _bin_note, _page_of, _paged, _pager, _project, _redirect, _render, _tag_param,
                     _transcript_names, _uuid, templates)
from app.models import ReportFinding

router = APIRouter(include_in_schema=False)
PICK_PAGE = 50


def _copy_highlight(h: Highlight) -> dict:
    """data-copy and data-link for a highlight card's "Copy with source" button."""
    db = object_session(h)
    who = reports.highlight_attribution(db, h) if db else "Not linked to an interview"
    return {"text": report_md.quote_with_source(h.text, who, h.start_ms),
            "link": reports.citation_link(h.project_id, h) or ""}


def _copy_quote(qv: reports.QuoteView) -> dict:
    return {"text": report_md.quote_with_source(qv.text, qv.attribution, qv.start_ms), "link": qv.link or ""}


templates.env.globals["copy_highlight"] = _copy_highlight
templates.env.globals["copy_quote"] = _copy_quote
templates.env.globals["since"] = reports.since


def _report(db: Session, p: Project, report_id: uuid.UUID) -> Report:
    r = reports.get(db, p.id, report_id)
    if r is None:
        raise HTTPException(404, "report not found")
    return r


def _here(p: Project, r: Report, frag: str = "") -> str:
    return f"/p/{p.id}/r/{r.id}" + (f"#{frag}" if frag else "")


@router.get("/p/{project_id}/reports", response_class=HTMLResponse)
def report_list(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    st = getattr(request.state, "plan_state", None)
    return _render(request, "reports.html", ws=ws, project=p, items=reports.list_for(db, p.id),
                   templates=report_templates.choices(db, ws, p, st),
                   own_templates=report_templates.own_for(db, ws, p), ws_editor=auth.workspace_editor(db, user, ws.id),
                   templates_allowed=report_templates.allowed(db, ws, st))


@router.post("/p/{project_id}/reports")
async def report_create(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    form = await request.form()
    try:
        r = report_templates.start(db, ws, p, user.id, str(form.get("title", "")), str(form.get("template", "")),
                                   getattr(request.state, "plan_state", None))
    except (reports.ReportError, report_templates.TemplateError) as e:
        return _redirect(f"/p/{p.id}/reports", str(e))
    db.commit()
    usage.record("report_created", p.workspace_id)
    return _redirect(_here(p, r))


@router.get("/p/{project_id}/r/{report_id}", response_class=HTMLResponse)
def report_page(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    return _report_page(request, db, p, ws, _report(db, p, report_id), user)


def _report_page(request: Request, db: Session, p: Project, ws, r: Report, user: User,
                 conflicts: list[reports.Conflict] | None = None, status_code: int = 200):
    st = getattr(request.state, "plan_state", None)
    if report_shares.sweep(db, ws, st):
        db.commit()
    rv = reports.view(db, p, r)
    talk = comments_web.discussion(request, db, p, ws, comments.target(db, p, "report", r.id), user)
    live = sum(1 for row in report_shares.links_for(db, r.id) if row.working)
    return _render(request, "report.html", status_code=status_code, ws=ws, project=p, rv=rv, r=r, talk=talk,
                   cited_by=decisions.citing_report(db, p.id, r.id), ws_editor=auth.workspace_editor(db, user, ws.id),
                   has_webhooks=db.scalar(select(func.count()).select_from(WebhookEndpoint).where(
                       WebhookEndpoint.workspace_id == ws.id, WebhookEndpoint.enabled.is_(True))) > 0,
                   missing=sorted(report_pdf.missing_characters(_all_text(rv)))[:12],
                   base_fp=reports.fingerprints(r, ("title",) + reports.SECTIONS),
                   finding_fp={fv.f.id: reports.fingerprints(fv.f, ("title", "body")) for fv in rv.findings},
                   changed=reports.changes(db, r, [fv.f for fv in rv.findings]), conflicts=conflicts or [],
                   live_links=live, notion_ready=db.get(IntegrationSetting, (ws.id, "notion")) is not None,
                   templates_allowed=report_templates.allowed(db, ws, st),
                   review_needed=report_review.required(db, ws, st),
                   is_reviewer=report_review.is_reviewer(db, ws, user),
                   approved_by=db.get(User, r.approved_by) if r.approved_by else None)


def _base(form, fields) -> dict[str, str] | None:
    """The fingerprints an edit form carried (``base_<field>``); None from a form or client that sends none."""
    got = {f: str(form[f"base_{f}"]) for f in fields if f"base_{f}" in form}
    return got or None


def _all_text(rv: reports.ReportView) -> str:
    r = rv.report
    parts = [r.title, *(getattr(r, s) for s in reports.SECTIONS)]
    for fv in rv.findings:
        parts += [fv.f.title, fv.f.body] + [q.text + q.attribution for q in fv.supports + fv.contradicts]
    parts += [q.text + q.attribution for q in rv.quotes]
    parts += [(s.title or "") + (s.participant or "") for s in rv.sources]
    return "".join(parts)


@router.post("/p/{project_id}/r/{report_id}/edit")
async def report_edit(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                      db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    db.refresh(r, with_for_update=True)  # a second save waits here, then merges against this one's result
    try:
        conflicts = reports.save(db, r, str(form.get("title", "")),
                                 {s: str(form[s]) for s in reports.SECTIONS if s in form}, user.id,
                                 _base(form, ("title",) + reports.SECTIONS))
    except reports.ReportError as e:
        return _redirect(_here(p, r, "text"), str(e))
    db.commit()
    if conflicts:
        db.refresh(r)
        return _report_page(request, db, p, ws, r, user, conflicts, status_code=409)
    return _redirect(_here(p, r, "text"), "Report saved.")


@router.post("/p/{project_id}/r/{report_id}/publish")
async def report_publish(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                         db: Session = SessionDep):
    """Mark the report published (or not). It stays inside the workspace; publishing is what webhooks hear about
    (app/webhooks.py, event report.published). Set with plain SQL so it isn't a new version of the text."""
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    on = (await request.form()).get("published") == "on"
    if on == (r.published_at is not None):
        return _redirect(_here(p, r, ""))
    if on and (why := report_review.blocked(db, ws, r, getattr(request.state, "plan_state", None))):
        return _redirect(_here(p, r, ""), why)
    when = webhooks.now() if on else None
    db.execute(update(Report).where(Report.id == r.id).values(published_at=when))
    set_committed_value(r, "published_at", when)  # so the session doesn't see a change to save as a version
    audit.record(db, "report.published" if on else "report.unpublished", request=request, actor=user,
                 workspace_id=p.workspace_id, target=audit.preview(r.title), project=p.name)
    if on:
        webhooks.emit(db, ws, p, "report.published", lambda q: webhooks.report_data(r, p))
        from app import automations
        automations.report_published(db, ws, p, r, user.id)  # "notice when a report is published", if on
    db.commit()
    return _redirect(_here(p, r, ""), "Marked published. People in the workspace see it as final." if on
                     else "No longer marked published.")


@router.post("/p/{project_id}/r/{report_id}/delete")
async def report_delete(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                        db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    report_shares.report_deleted(db, r)
    audit.record(db, "report.deleted", request=request, actor=user, workspace_id=p.workspace_id,
                 target=audit.preview(r.title), project=p.name)
    gone = recycle_bin.put(db, "report", r, actor=user)
    db.commit()
    return _redirect(f"/p/{p.id}/reports", f"Report deleted. Its highlights are still in the project.{_bin_note()}",
                     undo=(ws.slug, gone))


# --- findings ---------------------------------------------------------------------------------------

@router.post("/p/{project_id}/r/{report_id}/findings")
async def finding_add(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                      db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    try:
        f = reports.add_finding(db, r, str(form.get("title", "")), str(form.get("body", "")), user.id)
    except reports.ReportError as e:
        return _redirect(_here(p, r, "new-finding"), str(e))
    db.commit()
    return _redirect(_here(p, r, f"f-{f.id}"))


@router.post("/p/{project_id}/r/{report_id}/findings/{finding_id}/{action}")
async def finding_change(project_id: uuid.UUID, report_id: uuid.UUID, finding_id: uuid.UUID, action: str,
                         request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    frag, msg = f"f-{finding_id}", None
    try:
        if action == "edit":
            if db.get(ReportFinding, finding_id, with_for_update=True, populate_existing=True) is None:
                return _redirect(_here(p, r, "findings"), "Someone removed that finding while you were editing it, "
                                 "so your changes to it weren't saved.")
            conflicts = reports.edit_finding(db, r, finding_id, str(form.get("title", "")), str(form.get("body", "")),
                                             user.id, _base(form, ("title", "body")))
            if conflicts:
                db.commit()
                db.refresh(r)
                return _report_page(request, db, p, ws, r, user, conflicts, status_code=409)
            msg = "Finding saved."
        elif action == "delete":
            reports.delete_finding(db, r, finding_id)
            frag, msg = "findings", "Finding removed, with the quotes under it. The highlights are still in the project."
        elif action in ("up", "down"):
            reports.move_finding(db, r, finding_id, -1 if action == "up" else 1)
        else:
            raise HTTPException(404)
    except LookupError:
        raise HTTPException(404, "finding not found")
    except reports.ReportError as e:
        return _redirect(_here(p, r, frag), str(e))
    db.commit()
    return _redirect(_here(p, r, frag), msg)


# --- quotes -----------------------------------------------------------------------------------------

def _place(raw: str) -> uuid.UUID | None:
    """'report' for the report's own quotes, else a finding id."""
    return None if raw in ("", "report") else _uuid(raw)


@router.get("/p/{project_id}/r/{report_id}/add", response_class=HTMLResponse)
def quote_picker(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, to: str = "report",
                 stance: str = "supports", tag: str = "", q: str = "", user: User = WebUser,
                 db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    findings = reports.view(db, p, r).findings
    to_id = _place(to) if re.fullmatch(r"report|[0-9a-fA-F-]{36}", to or "report") else None
    if to_id is not None and to_id not in {fv.f.id for fv in findings}:
        to_id = None
    hq = select(Highlight).where(Highlight.project_id == p.id)
    tag_id = _tag_param(tag)
    if tag_id:
        hq = hq.where(Highlight.tags.any(Tag.id == tag_id))
    words = " ".join(q.split())[:200]
    if words:
        like = "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        hq = hq.where(Highlight.text.ilike(like, escape="\\"))
    total = db.scalar(select(func.count()).select_from(hq.subquery()))
    page = _page_of(request, total, PICK_PAGE)
    items = _paged(db, hq.order_by(Highlight.created_at.desc(), Highlight.id.desc()), page, PICK_PAGE)
    titles, _ = _transcript_names(db, p.id)
    return _render(request, "report_add.html", ws=ws, project=p, r=r, findings=findings, to_id=to_id,
                   stance="contradicts" if stance == "contradicts" and to_id else "supports",
                   items=items, titles=titles, used=reports.used_in(db, r.id), q=words, tag_id=tag_id,
                   tags=services.tags_for_project(db, p), tag_counts=spread.by_tag(db, ws.id, p.id),
                   total=total, pager=_pager(request, page, total, len(items), PICK_PAGE))


@router.post("/p/{project_id}/r/{report_id}/quotes")
async def quote_add(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                    db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    ids = []
    for raw in form.getlist("h"):
        try:
            ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    to = _place(str(form.get("to", "report")))
    frag = f"f-{to}" if to else "quotes"
    if not ids:
        return _redirect(f"/p/{p.id}/r/{r.id}/add?to={to or 'report'}", "Pick at least one highlight.")
    try:
        added, there = reports.add_quotes(db, r, p.id, ids, to, str(form.get("stance", "supports")))
    except LookupError:
        raise HTTPException(404, "finding not found")
    except reports.ReportError as e:
        return _redirect(_here(p, r, frag), str(e))
    db.commit()
    msg = f"Added {added} quote{'s' if added != 1 else ''}." if added else "Nothing new to add."
    if there:
        msg += f" {there} {'was' if there == 1 else 'were'} already there."
    return _redirect(_here(p, r, frag), msg)


@router.post("/p/{project_id}/r/{report_id}/quotes/{quote_id}/{action}")
async def quote_change(project_id: uuid.UUID, report_id: uuid.UUID, quote_id: uuid.UUID, action: str,
                       request: Request, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    back = str(form.get("back", "")) or "quotes"
    back = back if re.fullmatch(r"quotes|f-[0-9a-fA-F-]{36}", back) else "quotes"
    try:
        if action == "remove":
            reports.remove_quote(db, r, quote_id)
        elif action in reports.STANCES:
            reports.set_stance(db, r, quote_id, action)
        else:
            raise HTTPException(404)
    except LookupError:
        raise HTTPException(404, "quote not found")
    except reports.ReportError as e:
        return _redirect(_here(p, r, back), str(e))
    db.commit()
    return _redirect(_here(p, r, back))


# --- templates (app/report_templates.py) ------------------------------------------------------------------

@router.post("/p/{project_id}/r/{report_id}/template")
async def template_save(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                        db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    if form.get("scope") == "workspace" and not auth.workspace_editor(db, user, ws.id):
        raise HTTPException(403, "a template for every project needs the editor role in the workspace")
    try:
        t = report_templates.save_from(db, ws, p, r, user.id, str(form.get("name", "")),
                                       str(form.get("description", "")), form.get("scope") == "workspace",
                                       getattr(request.state, "plan_state", None))
    except report_templates.TemplateError as e:
        return _redirect(_here(p, r, "template"), str(e))
    audit.record(db, "report_template.created", request=request, actor=user, workspace_id=ws.id, target=t.name,
                 project=p.name, whole_workspace=t.project_id is None or None)
    db.commit()
    where = "every project in the workspace" if t.project_id is None else "this project"
    return _redirect(_here(p, r, "template"), f"Saved the template “{t.name}”. It is offered for new reports in {where}.")


@router.post("/p/{project_id}/report-templates/{template_id}/delete")
async def template_delete(project_id: uuid.UUID, template_id: str, request: Request, user: User = WebUser,
                          db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    if not auth.has_role(request.state.role, "editor"):  # deleting is allowed in a read-only workspace too
        raise HTTPException(403, "this needs the editor role in the workspace")
    try:
        t = report_templates.delete(db, ws, p, template_id)
    except LookupError:
        raise HTTPException(404, "template not found") from None
    if t.project_id is None and not auth.workspace_editor(db, user, ws.id):
        raise HTTPException(403, "a template for every project needs the editor role in the workspace")
    audit.record(db, "report_template.deleted", request=request, actor=user, workspace_id=ws.id, target=t.name)
    db.commit()
    return _redirect(f"/p/{p.id}/reports#templates", f"Deleted the template “{t.name}”. Reports made from it stay as they are.")


# --- PDF --------------------------------------------------------------------------------------------

def _filename(title: str, ext: str = "pdf") -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower()[:60] or "report"
    return f"{stem}.{ext}"


@router.get("/p/{project_id}/r/{report_id}/pdf")
def report_download(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                    db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    r = _report(db, p, report_id)
    base = get_settings().base_url or str(request.base_url)
    brand = report_branding.for_workspace(db, ws, getattr(request.state, "plan_state", None))
    data = report_pdf.render(reports.view(db, p, r), p.name, base, brand=brand)
    usage.record("report_pdf", ws.id)
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{_filename(r.title)}"',
        "Cache-Control": "no-store"})


@router.get("/p/{project_id}/r/{report_id}/md")
def report_markdown(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                    db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    r = _report(db, p, report_id)
    base = get_settings().base_url or str(request.base_url)
    brand = report_branding.for_workspace(db, ws, getattr(request.state, "plan_state", None))
    text = report_md.render(reports.view(db, p, r), p.name, base, brand=brand)
    usage.record("report_markdown", ws.id)
    name = _filename(r.title, "md")
    return Response(text, media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store"})

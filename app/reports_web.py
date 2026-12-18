"""Pages for research reports (app/reports.py) and their downloads: PDF (app/report_pdf.py) and Markdown
(app/report_md.py). Also the "Copy with source" text that highlight cards and report quotes put on the clipboard.

Same access rules as the rest of a project: anyone who can see the project reads its reports and downloads them;
editors build and change them. There is no outside link to a report (see app/reports.py).
"""
import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.attributes import set_committed_value

from app import (audit, comments, comments_web, decisions, recycle_bin, report_md, report_pdf, reports, services, spread,
                 usage, webhooks)
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import Highlight, Project, Report, Tag, User, WebhookEndpoint
from app.web import (WebUser, _bin_note, _page_of, _paged, _pager, _project, _redirect, _render, _tag_param,
                     _transcript_names, _uuid, templates)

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
    return _render(request, "reports.html", ws=ws, project=p, items=reports.list_for(db, p.id))


@router.post("/p/{project_id}/reports")
async def report_create(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    form = await request.form()
    try:
        r = reports.create(db, p, user.id, str(form.get("title", "")))
    except reports.ReportError as e:
        return _redirect(f"/p/{p.id}/reports", str(e))
    db.commit()
    usage.record("report_created", p.workspace_id)
    return _redirect(_here(p, r))


@router.get("/p/{project_id}/r/{report_id}", response_class=HTMLResponse)
def report_page(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    r = _report(db, p, report_id)
    rv = reports.view(db, p, r)
    talk = comments_web.discussion(request, db, p, ws, comments.target(db, p, "report", r.id), user)
    return _render(request, "report.html", ws=ws, project=p, rv=rv, r=r, talk=talk,
                   cited_by=decisions.citing_report(db, p.id, r.id),
                   has_webhooks=db.scalar(select(func.count()).select_from(WebhookEndpoint).where(
                       WebhookEndpoint.workspace_id == ws.id, WebhookEndpoint.enabled.is_(True))) > 0,
                   missing=sorted(report_pdf.missing_characters(_all_text(rv)))[:12])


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
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    try:
        reports.save(db, r, str(form.get("title", "")),
                     {s: str(form[s]) for s in reports.SECTIONS if s in form})
    except reports.ReportError as e:
        return _redirect(_here(p, r, "text"), str(e))
    db.commit()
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
    when = webhooks.now() if on else None
    db.execute(update(Report).where(Report.id == r.id).values(published_at=when))
    set_committed_value(r, "published_at", when)  # so the session doesn't see a change to save as a version
    audit.record(db, "report.published" if on else "report.unpublished", request=request, actor=user,
                 workspace_id=p.workspace_id, target=audit.preview(r.title), project=p.name)
    if on:
        webhooks.emit(db, ws, p, "report.published", lambda q: webhooks.report_data(r, p))
    db.commit()
    return _redirect(_here(p, r, ""), "Marked published. People in the workspace see it as final." if on
                     else "No longer marked published.")


@router.post("/p/{project_id}/r/{report_id}/delete")
async def report_delete(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                        db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    audit.record(db, "report.deleted", request=request, actor=user, workspace_id=p.workspace_id,
                 target=audit.preview(r.title), project=p.name)
    recycle_bin.put(db, "report", r, actor=user)
    db.commit()
    return _redirect(f"/p/{p.id}/reports", f"Report deleted. Its highlights are still in the project.{_bin_note()}")


# --- findings ---------------------------------------------------------------------------------------

@router.post("/p/{project_id}/r/{report_id}/findings")
async def finding_add(project_id: uuid.UUID, report_id: uuid.UUID, request: Request, user: User = WebUser,
                      db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    try:
        f = reports.add_finding(db, r, str(form.get("title", "")), str(form.get("body", "")))
    except reports.ReportError as e:
        return _redirect(_here(p, r, "new-finding"), str(e))
    db.commit()
    return _redirect(_here(p, r, f"f-{f.id}"))


@router.post("/p/{project_id}/r/{report_id}/findings/{finding_id}/{action}")
async def finding_change(project_id: uuid.UUID, report_id: uuid.UUID, finding_id: uuid.UUID, action: str,
                         request: Request, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    r = _report(db, p, report_id)
    form = await request.form()
    frag, msg = f"f-{finding_id}", None
    try:
        if action == "edit":
            reports.edit_finding(db, r, finding_id, str(form.get("title", "")), str(form.get("body", "")))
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
    data = report_pdf.render(reports.view(db, p, r), p.name, base)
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
    text = report_md.render(reports.view(db, p, r), p.name, base)
    usage.record("report_markdown", ws.id)
    name = _filename(r.title, "md")
    return Response(text, media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store"})

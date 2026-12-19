"""Pages for decision notes (app/decisions.py).

Same access rules as the rest of a project: anyone who can see the project reads its decisions; editors write and
change them. Owners, the Implemented status and the new-evidence check are the "decision_tracking" plan feature
(Team and Business on the hosted service, everything when self-hosted): billing.require() refuses setting them, and
the page only explains why.
"""
import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, billing, comments, comments_web, decisions, recycle_bin, services, spread, usage
from app.ai import evidence
from app.api.deps import SessionDep
from app.models import Decision, Highlight, Project, Tag, User, Workspace
from app.web import (WebUser, _bin_note, _page_of, _paged, _pager, _project, _redirect, _render, _tag_param,
                     _transcript_names, _uuid, templates)

router = APIRouter(include_in_schema=False)
PICK_PAGE = 50

templates.env.globals["decision_status_label"] = lambda s: decisions.STATUS_LABELS.get(s, s)


def _decision(db: Session, p: Project, decision_id: uuid.UUID) -> Decision:
    d = decisions.get(db, p.id, decision_id)
    if d is None:
        raise HTTPException(404, "decision not found")
    return d


def _here(p: Project, d: Decision, frag: str = "") -> str:
    return f"/p/{p.id}/d/{d.id}" + (f"#{frag}" if frag else "")


def _tracking(request: Request, db: Session, ws: Workspace) -> bool:
    return billing.allows(db, ws, decisions.FEATURE, getattr(request.state, "plan_state", None))


def _require_tracking(request: Request, db: Session, ws: Workspace) -> None:
    billing.require(db, ws, decisions.FEATURE, getattr(request.state, "plan_state", None))


@router.get("/p/{project_id}/decisions", response_class=HTMLResponse)
def decision_list(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    items = decisions.list_for(db, p.id)
    tracking = _tracking(request, db, ws)
    new = decisions.new_evidence_counts(db, p.id, [d for d, _, _ in items]) if tracking else {}
    owners = {u.id: u for u in db.scalars(select(User).where(User.id.in_({d.owner_id for d, _, _ in items
                                                                          if d.owner_id})))}
    return _render(request, "decisions.html", ws=ws, project=p, items=items, new=new, owners=owners,
                   tracking=tracking)


@router.post("/p/{project_id}/decisions")
async def decision_create(project_id: uuid.UUID, request: Request, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    form = await request.form()
    try:
        d = decisions.create(db, p, user, str(form.get("title", "")))
    except decisions.DecisionError as e:
        return _redirect(f"/p/{p.id}/decisions", str(e))
    db.commit()
    usage.record("decision_created", p.workspace_id)
    return _redirect(_here(p, d))


@router.get("/p/{project_id}/d/{decision_id}", response_class=HTMLResponse)
def decision_page(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                  db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "viewer")
    d = _decision(db, p, decision_id)
    tracking = _tracking(request, db, ws)
    dv = decisions.view(db, p, d, tracking)
    titles = _transcript_names(db, p.id)[0] if dv.new_evidence else {}
    talk = comments_web.discussion(request, db, p, ws, comments.target(db, p, "decision", d.id), user)
    return _render(request, "decision.html", ws=ws, project=p, d=d, dv=dv, tracking=tracking, titles=titles, talk=talk,
                   checks=evidence.checks_for(db, ws, user, 5, d.id),
                   weigh=evidence.allowed(db, ws, getattr(request.state, "plan_state", None)),
                   statuses=decisions.STATUSES, hints=decisions.STATUS_HINTS,
                   owners=decisions.possible_owners(db, p) if tracking else [],
                   link_choices=decisions.link_choices(db, p.id))


@router.post("/p/{project_id}/d/{decision_id}/edit")
async def decision_edit(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                        db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    form = await request.form()
    try:
        decisions.save(db, d, title=str(form.get("title", "")), question=str(form.get("question", "")),
                       outcome=str(form.get("outcome", "")), rationale=str(form.get("rationale", "")),
                       decided_on=str(form.get("decided_on", "")), decided_by=str(form.get("decided_by", "")))
    except decisions.DecisionError as e:
        return _redirect(_here(p, d, "text"), str(e))
    db.commit()
    return _redirect(_here(p, d), "Decision saved.")


@router.post("/p/{project_id}/d/{decision_id}/status")
async def decision_status(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                          db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    status = str((await request.form()).get("status", ""))
    if status in decisions.TRACKED_ONLY:
        _require_tracking(request, db, ws)
    try:
        decisions.set_status(db, d, status, user, _tracking(request, db, ws))
    except decisions.DecisionError as e:
        return _redirect(_here(p, d, "status"), str(e))
    db.commit()
    return _redirect(_here(p, d, "status"), f"Marked {decisions.STATUS_LABELS[status].lower()}.")


@router.post("/p/{project_id}/d/{decision_id}/owner")
async def decision_owner(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                         db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    _require_tracking(request, db, ws)
    d = _decision(db, p, decision_id)
    raw = str((await request.form()).get("owner", ""))
    before = d.owner_id
    try:
        decisions.set_owner(db, p, d, _uuid(raw) if raw else None, user)
    except decisions.DecisionError as e:
        return _redirect(_here(p, d, "status"), str(e))
    if d.owner_id != before:
        comments.notify_owner(db, d, d.owner_id, user)
    db.commit()
    return _redirect(_here(p, d, "status"), "Owner saved.")


@router.post("/p/{project_id}/d/{decision_id}/delete")
async def decision_delete(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                          db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    audit.record(db, "decision.deleted", request=request, actor=user, workspace_id=p.workspace_id,
                 target=audit.preview(d.title), project=p.name)
    gone = recycle_bin.put(db, "decision", d, actor=user)
    db.commit()
    return _redirect(f"/p/{p.id}/decisions",
                     f"Decision note deleted. Its highlights and reports are still in the project.{_bin_note()}",
                     undo=(ws.slug, gone))


# --- evidence ---------------------------------------------------------------------------------------

@router.get("/p/{project_id}/d/{decision_id}/add", response_class=HTMLResponse)
def evidence_picker(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, stance: str = "supports",
                    tag: str = "", q: str = "", user: User = WebUser, db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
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
    used = {e.highlight_id: e.stance for e in db.scalars(
        select(decisions.DecisionEvidence).where(decisions.DecisionEvidence.decision_id == d.id,
                                                 decisions.DecisionEvidence.highlight_id.is_not(None)))}
    return _render(request, "decision_add.html", ws=ws, project=p, d=d,
                   stance="contradicts" if stance == "contradicts" else "supports",
                   items=items, titles=titles, used=used, q=words, tag_id=tag_id,
                   tags=services.tags_for_project(db, p), tag_counts=spread.by_tag(db, ws.id, p.id),
                   total=total, pager=_pager(request, page, total, len(items), PICK_PAGE))


@router.post("/p/{project_id}/d/{decision_id}/evidence")
async def evidence_add(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                       db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    form = await request.form()
    ids = []
    for raw in form.getlist("h"):
        try:
            ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    stance = str(form.get("stance", "supports"))
    back = "new" if form.get("back") == "new" else "evidence"
    if not ids:
        return _redirect(f"/p/{p.id}/d/{d.id}/add?stance={'contradicts' if stance == 'contradicts' else 'supports'}",
                         "Pick at least one highlight.")
    try:
        added, there = decisions.add_evidence(db, d, p.id, ids, stance)
    except decisions.DecisionError as e:
        return _redirect(_here(p, d, back), str(e))
    db.commit()
    msg = f"Added {added} highlight{'s' if added != 1 else ''} as evidence." if added else "Nothing new to add."
    if there:
        msg += f" {there} {'was' if there == 1 else 'were'} already there."
    return _redirect(_here(p, d, back), msg)


@router.post("/p/{project_id}/d/{decision_id}/evidence/{evidence_id}/{action}")
async def evidence_change(project_id: uuid.UUID, decision_id: uuid.UUID, evidence_id: uuid.UUID, action: str,
                          request: Request, user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    try:
        if action == "remove":
            decisions.remove_evidence(db, d, evidence_id)
        elif action in ("supports", "contradicts"):
            decisions.set_stance(db, d, evidence_id, action)
        else:
            raise HTTPException(404)
    except LookupError:
        raise HTTPException(404, "evidence not found")
    except decisions.DecisionError as e:
        return _redirect(_here(p, d, "evidence"), str(e))
    db.commit()
    return _redirect(_here(p, d, "evidence"))


@router.post("/p/{project_id}/d/{decision_id}/checked")
async def evidence_checked(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                           db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    _require_tracking(request, db, ws)
    d = _decision(db, p, decision_id)
    decisions.mark_checked(d)
    db.commit()
    return _redirect(_here(p, d, "new"), "Checked. Only highlights added from now on will show here.")


# --- reports it rests on ----------------------------------------------------------------------------

@router.post("/p/{project_id}/d/{decision_id}/links")
async def link_add(project_id: uuid.UUID, decision_id: uuid.UUID, request: Request, user: User = WebUser,
                   db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    raw = str((await request.form()).get("to", ""))
    if not re.fullmatch(r"[rf]:[0-9a-fA-F-]{36}", raw):
        return _redirect(_here(p, d, "based-on"), "Pick a report or a finding.")
    try:
        decisions.add_link(db, p.id, d, raw)
    except decisions.DecisionError as e:
        return _redirect(_here(p, d, "based-on"), str(e))
    db.commit()
    return _redirect(_here(p, d, "based-on"))


@router.post("/p/{project_id}/d/{decision_id}/links/{link_id}/remove")
async def link_remove(project_id: uuid.UUID, decision_id: uuid.UUID, link_id: uuid.UUID, request: Request,
                      user: User = WebUser, db: Session = SessionDep):
    p, _ = _project(request, db, project_id, "editor")
    d = _decision(db, p, decision_id)
    try:
        decisions.remove_link(db, d, link_id)
    except LookupError:
        raise HTTPException(404, "link not found")
    db.commit()
    return _redirect(_here(p, d, "based-on"))

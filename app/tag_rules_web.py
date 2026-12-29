"""Tagging rules pages (app/tag_rules.py): /w/{slug}/tag-rules.

Everyone in the workspace reads the rules; editors and owners add, change and apply them. Adding, changing, turning
on and applying need the "tagging_rules" plan feature; turning a rule off or deleting it never does, even in a
read-only workspace, so a lapsed plan can always be tidied up.
"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, auth, billing, tag_rules
from app.api.deps import SessionDep
from app.models import Tag, TagRule, User, Workspace
from app.web import WebUser, _hidden, _redirect, _render, _uuid, _visible_tags, _ws

router = APIRouter(include_in_schema=False)


def _rule(db: Session, ws: Workspace, rule_id: str) -> tuple[TagRule, Tag]:
    rule = db.get(TagRule, _uuid(rule_id))
    if rule is None or rule.workspace_id != ws.id:
        raise HTTPException(404, "rule not found")
    return rule, db.get(Tag, rule.tag_id)


def _require(request: Request, db: Session, ws: Workspace) -> None:
    billing.require(db, ws, tag_rules.FEATURE, getattr(request.state, "plan_state", None))


def _editor(request: Request) -> None:
    if not auth.has_role(request.state.role, "editor"):
        raise HTTPException(403, f"this needs the editor role in the workspace (you are {request.state.role})")


def _page(request: Request, db: Session, ws: Workspace, **ctx) -> HTMLResponse:
    st = getattr(request.state, "plan_state", None)
    hidden = _hidden(request, db, ws)
    rows = [(r, t) for r, t in tag_rules.rules_for(db, ws.id) if not (t.project_id and t.project_id in hidden)]
    read_only = auth.read_only_project_ids(db, request.state.user, ws.id)
    tags = [t for t in _visible_tags(request, db, ws, select(Tag).where(Tag.workspace_id == ws.id))
            if t.project_id not in read_only]
    return _render(request, "tag_rules.html", ws=ws, rules=rows, tags=tags, read_only=read_only,
                   can_edit=auth.has_role(request.state.role, "editor"),
                   allowed=billing.allows(db, ws, tag_rules.FEATURE, st),
                   problem=billing.feature_problem(db, ws, tag_rules.FEATURE, st),
                   max_per_interview=tag_rules.MAX_PER_INTERVIEW, **ctx)


def _here(ws: Workspace, frag: str = "") -> str:
    return f"/w/{ws.slug}/tag-rules" + (f"#{frag}" if frag else "")


@router.get("/w/{slug}/tag-rules", response_class=HTMLResponse)
def rule_list(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _page(request, db, _ws(request, db, slug, "viewer"))


@router.post("/w/{slug}/tag-rules", response_class=HTMLResponse)
async def rule_add(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    form = await request.form()
    draft = {"tag_id": str(form.get("tag_id", "")), "phrases": str(form.get("phrases", "")),
             "new_interviews": form.get("new_interviews") == "on"}
    try:
        tag = tag_rules.check_tag(db, ws, draft["tag_id"])
        if tag.project_id and tag.project_id in _hidden(request, db, ws):
            raise tag_rules.RuleError("Pick a tag from this workspace.")
        auth.need_tag_role(auth.tag_role(db, user, tag.project_id, request.state.role), "editor")
        phrases = tag_rules.parse_phrases(draft["phrases"])
    except tag_rules.RuleError as e:
        return _page(request, db, ws, error=str(e), draft=draft)
    if form.get("action") == "preview":
        pv = tag_rules.preview(db, ws, tag, phrases, draft["new_interviews"], _hidden(request, db, ws))
        return _page(request, db, ws, draft=draft, preview=pv)
    _require(request, db, ws)
    try:
        rule = tag_rules.create(db, ws, user.id, tag, phrases, draft["new_interviews"])
    except tag_rules.RuleError as e:
        return _page(request, db, ws, error=str(e), draft=draft)
    audit.record(db, "tag_rule.created", request=request, actor=user, workspace_id=ws.id, target=tag.name,
                 phrases=audit.preview("; ".join(phrases), 200),
                 new_interviews="yes" if rule.new_interviews else "no")
    db.commit()
    return _redirect(_here(ws, f"rule-{rule.id}"),
                     f"Rule added. New highlights that match get the tag {tag.name}. Existing ones are left as they "
                     "are until you apply the rule to them.")


@router.post("/w/{slug}/tag-rules/{rule_id}/edit", response_class=HTMLResponse)
async def rule_edit(slug: str, rule_id: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "editor")
    rule, tag = _rule(db, ws, rule_id)
    if tag.project_id and tag.project_id in _hidden(request, db, ws):
        raise HTTPException(404, "rule not found")
    auth.need_tag_role(auth.tag_role(db, user, tag.project_id, request.state.role), "editor")
    form = await request.form()
    try:
        phrases = tag_rules.parse_phrases(str(form.get("phrases", "")))
    except tag_rules.RuleError as e:
        return _page(request, db, ws, error=str(e), error_rule=rule.id)
    new_interviews = form.get("new_interviews") == "on"
    _require(request, db, ws)
    if phrases == rule.phrases and new_interviews == rule.new_interviews:
        return _redirect(_here(ws, f"rule-{rule.id}"), "Saved. Nothing changed.")
    old = "; ".join(rule.phrases)
    rule.phrases, rule.new_interviews, rule.updated_at = phrases, new_interviews, auth.now()
    audit.record(db, "tag_rule.changed", request=request, actor=user, workspace_id=ws.id, target=tag.name,
                 old=audit.preview(old, 200), new=audit.preview("; ".join(phrases), 200),
                 new_interviews="yes" if new_interviews else "no")
    db.commit()
    return _redirect(_here(ws, f"rule-{rule.id}"), "Rule saved. It applies to new highlights from now on.")


@router.post("/w/{slug}/tag-rules/{rule_id}/{action}", response_class=HTMLResponse)
def rule_action(slug: str, rule_id: str, action: str, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    if action in ("off", "delete"):  # always possible, even when the plan has made the workspace read-only
        ws = _ws(request, db, slug, "viewer")
        _editor(request)
    elif action in ("on", "preview", "apply"):
        ws = _ws(request, db, slug, "editor")
    else:
        raise HTTPException(404, "not found")
    rule, tag = _rule(db, ws, rule_id)
    hidden = _hidden(request, db, ws)
    if tag.project_id and tag.project_id in hidden:
        raise HTTPException(404, "rule not found")
    auth.need_tag_role(auth.tag_role(db, user, tag.project_id, request.state.role), "editor")
    # existing highlights change only where this person may edit
    hidden = [*hidden, *auth.read_only_project_ids(db, user, ws.id)]
    if action == "off":
        if rule.enabled:
            rule.enabled = False
            audit.record(db, "tag_rule.turned_off", request=request, actor=user, workspace_id=ws.id, target=tag.name)
            db.commit()
        return _redirect(_here(ws, f"rule-{rule.id}"), "Rule turned off. Tags it already added stay.")
    if action == "delete":
        audit.record(db, "tag_rule.deleted", request=request, actor=user, workspace_id=ws.id, target=tag.name,
                     phrases=audit.preview("; ".join(rule.phrases), 200))
        db.delete(rule)
        db.commit()
        return _redirect(_here(ws), "Rule deleted. Tags it already added stay.")
    if action == "preview":
        pv = tag_rules.preview(db, ws, tag, rule.phrases, False, hidden)
        return _page(request, db, ws, existing=pv, existing_rule=rule.id)
    _require(request, db, ws)
    if action == "on":
        if not rule.enabled:
            rule.enabled = True
            audit.record(db, "tag_rule.turned_on", request=request, actor=user, workspace_id=ws.id, target=tag.name)
            db.commit()
        return _redirect(_here(ws, f"rule-{rule.id}"), "Rule turned on.")
    n = tag_rules.apply_existing(db, ws, rule, tag, hidden)
    audit.record(db, "tag_rule.applied", request=request, actor=user, workspace_id=ws.id, target=tag.name,
                 highlights=n)
    db.commit()
    if not n:
        return _redirect(_here(ws, f"rule-{rule.id}"), "No existing highlights needed the tag.")
    return _redirect(_here(ws, f"rule-{rule.id}"),
                     f"Tagged {n} existing highlight{'s' if n != 1 else ''} {tag.name}.")

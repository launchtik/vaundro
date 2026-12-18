"""Redaction pages and API (app/redaction.py, master plan step 68).

- /p/{pid}/t/{tid}/redact: editors see what looks sensitive in an interview, tick what should go, and confirm.
  Opening the page or pressing Find changes nothing; only the confirmed POST does.
- /w/{slug}/redaction: the workspace's redaction rules. Everyone reads them; owners change them (Business plan).
- POST /api/v1/projects/{pid}/transcripts/{tid}/redaction/preview and .../redaction: the same through the API.

The activity log records that an interview was redacted, how many values of each kind and where else words were
replaced, never the values. Showing the page records a view in the transcript access log, as the interview page does.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import access_log, audit, auth, billing, redaction
from app.api.deps import SessionDep, get_project, require_role
from app.models import Project, RedactionRules, Transcript, User, Workspace
from app.web import WebUser, _project, _redirect, _render, _transcript, _ws

router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/projects/{project_id}", tags=["redaction"])


def rules_for(db: Session, ws_id: uuid.UUID) -> RedactionRules | None:
    return db.get(RedactionRules, ws_id)


def _defaults(db: Session, ws: Workspace) -> tuple[list[str], list[str]]:
    """(kinds ticked to begin with, the workspace's saved terms). Saved rules keep working after a plan change."""
    r = rules_for(db, ws.id)
    if r is None:
        return list(redaction.BUILT_IN), []
    return redaction.parse_kinds(r.kinds) or list(redaction.BUILT_IN), list(r.terms or [])


def _st(request: Request):
    return getattr(request.state, "plan_state", None)


def _check_terms(db: Session, ws: Workspace, terms: list[str], st=None) -> None:
    if terms and not billing.allows(db, ws, redaction.TERMS_FEATURE, st):
        raise redaction.RedactionError(billing.feature_problem(db, ws, redaction.TERMS_FEATURE, st)
                                       or "Your own terms aren't on this workspace's plan.")


def _summary(eff: redaction.Effects) -> dict[str, int]:
    out = {"highlights": eff.highlights, "saved_versions": eff.versions, "quotes": eff.quotes, "ai_results": eff.ai,
           "recycle_bin": eff.bin, "webhook_messages": eff.webhooks}
    return {k: v for k, v in out.items() if v}


def apply(db: Session, request: Request, ws: Workspace, p: Project, t: Transcript, *, kinds: list[str],
          terms: list[str], keys: list[str], base: str, delete_exports: bool, user: User) -> tuple[int, int, object]:
    """Redact the values ``keys`` (from a preview made with ``kinds`` and ``terms`` of interview version ``base``).
    Returns (values, places, effects). Raises RedactionError with words for the person."""
    _check_terms(db, ws, terms, _st(request))
    _, rule_terms = _defaults(db, ws)
    if delete_exports and not auth.has_role(request.state.role, "owner"):
        raise redaction.RedactionError("Only owners can delete stored exports.")
    if not keys:
        raise redaction.RedactionError("Tick at least one detail to redact.")
    db.refresh(t, with_for_update=True)
    if redaction.fingerprint(t) != base:
        raise redaction.RedactionError("The interview changed since you looked. Check the list again before you "
                                       "redact.")
    picked = redaction.chosen(redaction.detect(t, kinds, terms, rule_terms), keys)
    if len(picked) != len(set(keys)):
        raise redaction.RedactionError("Some of the ticked details are no longer in the interview. Check the list "
                                       "again before you redact.")
    places = sum(f.count for f in picked)
    eff = redaction.run(db, t, picked, actor_id=user.id, write=True, delete_exports=delete_exports)
    audit.record(db, "transcript.redacted", request=request, actor=user, workspace_id=ws.id, target=t.title,
                 project=p.name, kinds=redaction.label_summary(picked), places=places,
                 also_changed=_summary(eff) or None, exports_deleted=eff.exports_deleted or None)
    db.commit()
    return len(picked), places, eff


# --- the interview's Redact page --------------------------------------------------------------------------------

def _page(request: Request, db: Session, ws: Workspace, p: Project, t: Transcript, *, kinds: list[str],
          terms: list[str], ticked: set[str] | None = None, error: str | None = None, status: int = 200):
    st = _st(request)
    _, rule_terms = _defaults(db, ws)
    findings = redaction.detect(t, kinds, terms, rule_terms)
    eff = redaction.run(db, t, findings, write=False) if findings else redaction.Effects()
    groups: dict[str, list] = {}
    for f in findings:
        groups.setdefault(f.kind, []).append((f, redaction.snippets(t, f)))
    order = [*redaction.BUILT_IN, "term"]
    access_log.record_request_view(db, request, t, ws.id)
    db.commit()
    return _render(request, "redact.html", status_code=status, ws=ws, project=p, t=t,
                   groups=[(k, groups[k]) for k in order if k in groups], kinds=kinds, terms=terms,
                   rule_terms=rule_terms, findings=findings, ticked=ticked, eff=eff,
                   kind_names={k: v[0] for k, v in redaction.KINDS.items()} | {"term": "Terms"},
                   base=redaction.fingerprint(t), error=error,
                   terms_allowed=billing.allows(db, ws, redaction.TERMS_FEATURE, st),
                   is_owner=auth.has_role(request.state.role, "owner"),
                   last=redaction.last_redacted(db, t), max_terms=redaction.MAX_TERMS)


def _form_lists(form) -> tuple[list[str], str]:
    return redaction.parse_kinds(form.getlist("kinds")), str(form.get("terms") or "")


@router.get("/p/{project_id}/t/{transcript_id}/redact", response_class=HTMLResponse)
def redact_page(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, user: User = WebUser,
                db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    kinds, _ = _defaults(db, ws)
    return _page(request, db, ws, p, t, kinds=kinds, terms=[])


@router.post("/p/{project_id}/t/{transcript_id}/redact/find", response_class=HTMLResponse)
async def redact_find(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, user: User = WebUser,
                      db: Session = SessionDep):
    """Look again with other kinds or terms. Changes nothing (POST only so the terms stay out of addresses)."""
    p, ws = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    kinds, raw = _form_lists(await request.form())
    try:
        terms = redaction.parse_terms(raw)
        _check_terms(db, ws, terms, _st(request))
    except redaction.RedactionError as e:
        return _page(request, db, ws, p, t, kinds=kinds, terms=[], error=str(e), status=422)
    return _page(request, db, ws, p, t, kinds=kinds, terms=terms)


@router.post("/p/{project_id}/t/{transcript_id}/redact")
async def redact_apply(project_id: uuid.UUID, transcript_id: uuid.UUID, request: Request, user: User = WebUser,
                       db: Session = SessionDep):
    p, ws = _project(request, db, project_id, "editor")
    t = _transcript(db, p, transcript_id)
    form = await request.form()
    kinds, raw = _form_lists(form)
    keys = [str(k) for k in form.getlist("values")]
    try:
        terms = redaction.parse_terms(raw)
        n, places, eff = apply(db, request, ws, p, t, kinds=kinds, terms=terms, keys=keys,
                               base=str(form.get("base") or ""), delete_exports=form.get("delete_exports") == "on",
                               user=user)
    except redaction.RedactionError as e:
        db.rollback()
        try:
            terms = redaction.parse_terms(raw)
        except redaction.RedactionError:
            terms = []
        return _page(request, db, ws, p, t, kinds=kinds, terms=terms, ticked=set(keys), error=str(e), status=422)
    msg = (f"Redacted {n} detail{'s' if n != 1 else ''} in {places} place{'s' if places != 1 else ''}"
           + (", and in its copies" if _summary(eff) else "") + ".")
    if eff.exports_deleted:
        msg += f" {eff.exports_deleted} stored export{'s' if eff.exports_deleted != 1 else ''} deleted."
    if eff.own_writing:
        msg += " Text people wrote themselves still has some of them: the Redact page lists where."
    return _redirect(f"/p/{p.id}/t/{t.id}", msg)


# --- workspace rules --------------------------------------------------------------------------------------------

def _rules_page(request: Request, db: Session, ws: Workspace, error: str | None = None, status: int = 200,
                draft: dict | None = None):
    st = _st(request)
    r = rules_for(db, ws.id)
    kinds, terms = _defaults(db, ws)
    return _render(request, "redaction_rules.html", status_code=status, ws=ws, rules=r, kinds=kinds, terms=terms,
                   remind=bool(r and r.remind), draft=draft, error=error,
                   kind_names={k: v[0] for k, v in redaction.KINDS.items()},
                   is_owner=auth.has_role(request.state.role, "owner"),
                   allowed=billing.allows(db, ws, redaction.RULES_FEATURE, st),
                   problem=billing.feature_problem(db, ws, redaction.RULES_FEATURE, st),
                   max_terms=redaction.MAX_TERMS)


@router.get("/w/{slug}/redaction", response_class=HTMLResponse)
def rules_page(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    return _rules_page(request, db, _ws(request, db, slug, "viewer"))


@router.post("/w/{slug}/redaction", response_class=HTMLResponse)
async def rules_save(slug: str, request: Request, user: User = WebUser, db: Session = SessionDep):
    ws = _ws(request, db, slug, "owner")
    billing.require(db, ws, redaction.RULES_FEATURE, _st(request))
    form = await request.form()
    kinds = redaction.parse_kinds(form.getlist("kinds"))
    raw = str(form.get("terms") or "")
    remind = form.get("remind") == "on"
    try:
        terms = redaction.parse_terms(raw)
    except redaction.RedactionError as e:
        return _rules_page(request, db, ws, error=str(e), status=422,
                           draft={"terms": raw, "kinds": kinds, "remind": remind})
    r = rules_for(db, ws.id) or RedactionRules(workspace_id=ws.id)
    r.terms, r.kinds, r.remind, r.updated_by = terms, kinds, remind, user.id
    db.add(r)
    audit.record(db, "redaction.rules_changed", request=request, actor=user, workspace_id=ws.id,
                 terms=len(terms), kinds=",".join(kinds) or "none", reminder="on" if remind else "off")
    db.commit()
    return _redirect(f"/w/{ws.slug}/redaction", "Redaction rules saved.")


# --- API --------------------------------------------------------------------------------------------------------

class PreviewIn(BaseModel):
    kinds: list[str] | None = Field(None, description="email, phone, address, name, payment; default: the "
                                                      "workspace's rules, or all of them")
    terms: list[str] = Field(default_factory=list, description="your own words or phrases (Team and Business)")


class ApplyIn(PreviewIn):
    values: list[str] = Field(..., description="keys from the preview to redact")
    fingerprint: str = Field(..., description="the preview's fingerprint; refused if the interview changed since")
    delete_scheduled_exports: bool = False


def _api_inputs(db: Session, project: Project, body: PreviewIn) -> tuple[Workspace, list[str], list[str]]:
    ws = db.get(Workspace, project.workspace_id)
    kinds = redaction.parse_kinds(body.kinds) if body.kinds is not None else _defaults(db, ws)[0]
    try:
        terms = redaction.parse_terms(body.terms)
        _check_terms(db, ws, terms)
    except redaction.RedactionError as e:
        raise HTTPException(422, str(e))
    return ws, kinds, terms


def _api_transcript(db: Session, project: Project, transcript_id: uuid.UUID) -> Transcript:
    t = db.get(Transcript, transcript_id)
    if t is None or t.project_id != project.id:
        raise HTTPException(404, "transcript not found")
    return t


@api_router.post("/transcripts/{transcript_id}/redaction/preview")
def api_preview(transcript_id: uuid.UUID, body: PreviewIn, request: Request,
                project: Project = Depends(get_project), db: Session = SessionDep):
    """What looks sensitive in the interview. Changes nothing; the values and where they are come back so a person
    can choose. Not anonymization: patterns miss things and flag things that are fine."""
    t = _api_transcript(db, project, transcript_id)
    ws, kinds, terms = _api_inputs(db, project, body)
    findings = redaction.detect(t, kinds, terms, _defaults(db, ws)[1])
    eff = redaction.run(db, t, findings, write=False) if findings else redaction.Effects()
    access_log.record_request_view(db, request, t, ws.id)
    db.commit()
    return {"fingerprint": redaction.fingerprint(t), "kinds": kinds,
            "findings": [{"key": f.key, "kind": f.kind, "value": f.value, "label": f.label, "source": f.source,
                          "count": f.count, "places": [{"field": w, "start": a, "end": b} for w, a, b in f.places]}
                         for f in findings],
            "also_changes": _summary(eff), "scheduled_exports_with_it": eff.exports,
            "not_changed": [{"what": w, "link": link} for w, link in eff.own_writing]}


@api_router.post("/transcripts/{transcript_id}/redaction")
def api_apply(transcript_id: uuid.UUID, body: ApplyIn, request: Request, project: Project = Depends(get_project),
              db: Session = SessionDep):
    """Redact the chosen values from the interview and its copies (version history, quotes, AI results, recycle
    bin, stored webhook messages). It can't be undone."""
    t = _api_transcript(db, project, transcript_id)
    ws, kinds, terms = _api_inputs(db, project, body)
    if body.delete_scheduled_exports:
        require_role(request, "owner")
    try:
        n, places, eff = apply(db, request, ws, project, t, kinds=kinds, terms=terms, keys=body.values,
                               base=body.fingerprint, delete_exports=body.delete_scheduled_exports,
                               user=request.state.user)
    except redaction.RedactionError as e:
        db.rollback()
        raise HTTPException(409 if "changed" in str(e) or "no longer" in str(e) else 422, str(e))
    return {"redacted": n, "places": places, "also_changed": _summary(eff),
            "scheduled_exports_deleted": eff.exports_deleted,
            "not_changed": [{"what": w, "link": link} for w, link in eff.own_writing]}

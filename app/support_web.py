"""Help and support pages (master plan steps 37 and 37a; app/help.py, app/support.py, docs/support.md).

    GET  /help                              the help page: every AI and transcription error, what it means, fixes
    GET  /support                           your support requests
    GET  /support/new?topic=&about=         things to try first for the chosen topic, then the form
    POST /support/new                       open a request
    GET  /support/{number}                  one request and its history
    POST /support/{number}/reply            add to it (opens it again if it was waiting or resolved)
    POST /support/{number}/resolve          mark it resolved
    GET  /ops/support                       the operator's queue (operators only, like /ops)
    GET  /ops/support/{number}              one request, with saved replies
    POST /ops/support/{number}/reply        answer, then wait on the customer, resolve, or keep it open
    POST /ops/support/{number}/status       change the status without writing
    GET  /ops/support/templates             saved replies; POST to add or change, POST .../delete to remove

Requests belong to an account, not a workspace: anyone signed in can open one, and sees only their own. Someone
else's request answers "not found", like a missing one. The demo has no support requests.
"""
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, auth, help as help_topics, ops, support
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import SupportTemplate, User
from app.web import WebUser, _redirect, _render, render_not_found

router = APIRouter()


@router.get("/help", response_class=HTMLResponse, include_in_schema=False)
def help_page(request: Request, db: Session = SessionDep):
    if getattr(request.state, "user", None) is None and auth.bearer(request) is None:
        request.state.user = auth.resolve(request, db)  # the page is open to everyone; signed in, it has the sidebar
    return _render(request, "help.html", groups=help_topics.by_group(), categories=help_topics.CATEGORIES)


def _demo(request: Request):
    if get_settings().demo_mode:
        return _render(request, "support_demo.html")
    return None


@router.get("/support", response_class=HTMLResponse, include_in_schema=False)
def my_requests(request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _demo(request)) is not None:
        return page
    return _render(request, "support_list.html", tickets=support.for_user(db, user),
                   labels=support.STATUS_LABELS, categories=help_topics.CATEGORY_LABELS)


@router.get("/support/new", response_class=HTMLResponse, include_in_schema=False)
def new_request(request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _demo(request)) is not None:
        return page
    topic = request.query_params.get("topic", "")
    if topic not in help_topics.CATEGORY_LABELS:
        topic = ""
    about = help_topics.topic(request.query_params.get("about"))
    if about and about.group != topic:
        about = None
    workspaces = [ws for ws, _ in auth.all_workspaces_for(db, user)]
    return _render(request, "support_new.html", topic=topic, about=about, categories=help_topics.CATEGORIES,
                   suggestions=help_topics.suggestions(topic) if topic else [], workspaces=workspaces,
                   form=dict(subject=about.title if about else "", body="", workspace=""))


@router.post("/support/new", include_in_schema=False)
def create_request(request: Request, category: Annotated[str, Form()] = "", subject: Annotated[str, Form()] = "",
                   body: Annotated[str, Form()] = "", workspace: Annotated[str, Form()] = "",
                   user: User = WebUser, db: Session = SessionDep):
    if (page := _demo(request)) is not None:
        return page
    mine = {str(ws.id): ws for ws, _ in auth.all_workspaces_for(db, user)}
    ws = mine.get(workspace)  # only the user's own workspaces; anything else is ignored
    try:
        t = support.open_ticket(db, user, category, subject, body, ws)
    except support.SupportError as e:
        db.rollback()
        return _render(request, "support_new.html", status_code=422, msg=e.message, topic=category
                       if category in help_topics.CATEGORY_LABELS else "", about=None,
                       categories=help_topics.CATEGORIES, suggestions=[], workspaces=list(mine.values()),
                       form=dict(subject=subject, body=body, workspace=workspace))
    audit.record(db, "support.opened", request=request, actor=user, workspace_id=ws.id if ws else None,
                 target=f"#{t.number}")
    db.commit()
    return _redirect(f"/support/{t.number}", "Sent. We'll answer here, and email you when we do.")


def _mine(request: Request, db: Session, user: User, number: int):
    return support.get_for_user(db, user, number)


@router.get("/support/{number}", response_class=HTMLResponse, include_in_schema=False)
def show_request(number: int, request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _demo(request)) is not None:
        return page
    t = _mine(request, db, user, number)
    if t is None:
        return render_not_found(request)
    return _render(request, "support_ticket.html", t=t, messages=support.messages(db, t),
                   labels=support.STATUS_LABELS, categories=help_topics.CATEGORY_LABELS,
                   workspace=_ws_name(db, t))


def _ws_name(db: Session, t) -> str | None:
    from app.models import Workspace
    ws = db.get(Workspace, t.workspace_id) if t.workspace_id else None
    return ws.name if ws else None


@router.post("/support/{number}/reply", include_in_schema=False)
def reply_request(number: int, request: Request, body: Annotated[str, Form()] = "",
                  user: User = WebUser, db: Session = SessionDep):
    if (page := _demo(request)) is not None:
        return page
    t = _mine(request, db, user, number)
    if t is None:
        return render_not_found(request)
    try:
        support.customer_reply(db, user, t, body)
    except support.SupportError as e:
        db.rollback()
        return _redirect(f"/support/{number}#reply", e.message)
    db.commit()
    return _redirect(f"/support/{number}#reply", "Sent.")


@router.post("/support/{number}/resolve", include_in_schema=False)
def resolve_request(number: int, request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _demo(request)) is not None:
        return page
    t = _mine(request, db, user, number)
    if t is None:
        return render_not_found(request)
    if t.status != "resolved":
        support.customer_resolve(db, t)
        db.commit()
    return _redirect(f"/support/{number}", "Marked resolved. Write again here any time to open it again.")


# --- operator ------------------------------------------------------------------------------------------------

def _operator(request: Request, user: User):
    """None when the operator may go on; otherwise the page to return (as /ops does)."""
    state = ops.access(user)
    if state == "hidden":
        return render_not_found(request)
    if state == "needs_2fa":
        return _render(request, "ops_2fa.html", status_code=403)
    return None


@router.get("/ops/support", response_class=HTMLResponse, include_in_schema=False)
def ops_queue(request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _operator(request, user)) is not None:
        return page
    show = request.query_params.get("show", "active")
    if show not in ("active", "all") + support.STATUSES:
        show = "active"
    audit.record(db, "operator.support_queue_opened", request=request, actor=user)  # lists customers' emails
    db.commit()
    return _render(request, "ops_support.html", rows=support.queue(db, None if show == "all" else show),
                   counts=support.counts(db), show=show, labels=support.OPERATOR_STATUS_LABELS,
                   categories=help_topics.CATEGORY_LABELS, now=support.now(), ago=ops.ago)


@router.get("/ops/support/templates", response_class=HTMLResponse, include_in_schema=False)
def ops_templates(request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _operator(request, user)) is not None:
        return page
    edit = request.query_params.get("edit", "")
    audit.record(db, "operator.support_templates_opened", request=request, actor=user)
    db.commit()
    return _render(request, "ops_templates.html", templates=support.templates(db),
                   editing=int(edit) if edit.isdigit() else None)


@router.post("/ops/support/templates", include_in_schema=False)
def ops_save_template(request: Request, name: Annotated[str, Form()] = "", body: Annotated[str, Form()] = "",
                      template_id: Annotated[str, Form()] = "", user: User = WebUser, db: Session = SessionDep):
    if ops.access(user) != "open":
        return render_not_found(request)
    try:
        tpl = support.save_template(db, name, body, int(template_id) if template_id.isdigit() else None)
    except support.SupportError as e:
        db.rollback()
        return _redirect("/ops/support/templates", e.message)
    audit.record(db, "operator.support_template_saved", request=request, actor=user, target=str(tpl.id))
    db.commit()
    return _redirect(f"/ops/support/templates#tpl-{tpl.id}", "Saved.")


@router.post("/ops/support/templates/{template_id}/delete", include_in_schema=False)
def ops_delete_template(template_id: int, request: Request, user: User = WebUser, db: Session = SessionDep):
    if ops.access(user) != "open":
        return render_not_found(request)
    tpl = db.get(SupportTemplate, template_id)
    if tpl is not None:
        db.delete(tpl)
        audit.record(db, "operator.support_template_deleted", request=request, actor=user, target=str(template_id))
        db.commit()
    return _redirect("/ops/support/templates", "Deleted.")


@router.get("/ops/support/{number}", response_class=HTMLResponse, include_in_schema=False)
def ops_ticket(number: int, request: Request, user: User = WebUser, db: Session = SessionDep):
    if (page := _operator(request, user)) is not None:
        return page
    t = support.get(db, number)
    if t is None:
        return render_not_found(request)
    customer = db.get(User, t.user_id)
    tpls = support.templates(db)
    use = request.query_params.get("template", "")
    draft = next((x.body for x in tpls if str(x.id) == use), "")
    audit.record(db, "operator.support_opened", request=request, actor=user, target=f"#{t.number}")
    db.commit()
    return _render(request, "ops_ticket.html", t=t, messages=support.messages(db, t), customer=customer,
                   workspace=_ws_name(db, t), templates=tpls, draft=draft, labels=support.OPERATOR_STATUS_LABELS,
                   categories=help_topics.CATEGORY_LABELS, now=support.now(), ago=ops.ago,
                   hours=support.reply_hours(t.priority))


@router.post("/ops/support/{number}/reply", include_in_schema=False)
def ops_reply(number: int, request: Request, body: Annotated[str, Form()] = "", then: Annotated[str, Form()] = "waiting",
              user: User = WebUser, db: Session = SessionDep):
    if ops.access(user) != "open":
        return render_not_found(request)
    t = support.get(db, number)
    if t is None:
        return render_not_found(request)
    try:
        support.operator_reply(db, user, t, body, then)
    except support.SupportError as e:
        db.rollback()
        return _redirect(f"/ops/support/{number}#reply", e.message)
    audit.record(db, "operator.support_replied", request=request, actor=user, target=f"#{t.number}", status=then)
    db.commit()
    return _redirect(f"/ops/support/{number}", f"Reply sent. Now: {support.OPERATOR_STATUS_LABELS[then].lower()}.")


@router.post("/ops/support/{number}/status", include_in_schema=False)
def ops_status(number: int, request: Request, status: Annotated[str, Form()] = "",
               user: User = WebUser, db: Session = SessionDep):
    if ops.access(user) != "open":
        return render_not_found(request)
    t = support.get(db, number)
    if t is None:
        return render_not_found(request)
    try:
        support.set_status(t, status)
    except support.SupportError as e:
        return _redirect(f"/ops/support/{number}", e.message)
    audit.record(db, "operator.support_status", request=request, actor=user, target=f"#{t.number}", status=status)
    db.commit()
    return _redirect(f"/ops/support/{number}", f"Now: {support.OPERATOR_STATUS_LABELS[status].lower()}.")

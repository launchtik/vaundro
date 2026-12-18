"""The operator's admin dashboard: GET /ops and recording a restore drill. See app/ops.py.

"Not found" for everyone who isn't an operator (OPERATOR_EMAILS), so the page doesn't show that it exists.
An operator account without two-factor sign-in gets a page asking to turn it on first.
"""
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import audit, billing, error_reports, onboarding, ops, support
from app import funnel as conversion
from app.api.deps import SessionDep
from app.config import get_settings
from app.models import User
from app.web import WebUser, _redirect, _render, render_not_found

router = APIRouter()


@router.get("/ops", response_class=HTMLResponse, include_in_schema=False)
def ops_page(request: Request, funnel: int = 30, user: User = WebUser, db: Session = SessionDep):
    state = ops.access(user)
    if state == "hidden":
        return render_not_found(request)
    if state == "needs_2fa":
        return _render(request, "ops_2fa.html", status_code=403)
    now = billing.now()
    days = funnel if funnel in conversion.WINDOWS else 30
    rows, total = ops.customers(db)
    rev = ops.revenue(db, now)
    page = dict(
        now=now, hosted=billing.enabled(), rev=rev, costs=ops.costs(db, rev, now=now), rows=rows, total=total,
        counts=ops.status_counts(rows), funnel=onboarding.funnel(db), steps=onboarding.STEPS,
        infra=ops.infrastructure(db, now=now), trial_days=get_settings().hosted_trial_days,
        money=ops.money, size=ops.size, ago=ops.ago, renewal_days=ops.RENEWAL_DAYS,
        drill_due_days=ops.DRILL_DUE_DAYS, errors_on=error_reports.enabled(),
        resend_hook=get_settings().resend_webhook_secret is not None, errors_env=error_reports.environment(),
        support=support.counts(db), tickets=support.open_by_workspace(db),
        conv=conversion.build(db, days, now, get_settings().hosted_trial_days) if billing.enabled() else None,
        funnel_days=days,
        windows=conversion.WINDOWS, funnel_steps=conversion.STEPS)
    audit.record(db, "operator.dashboard_opened", request=request, actor=user)
    db.commit()
    return _render(request, "ops.html", **page)


@router.post("/ops/restore-drill", include_in_schema=False)
def record_drill(request: Request, copy_key: Annotated[str, Form()] = "",
                 user: User = WebUser, db: Session = SessionDep):
    if ops.access(user) != "open":
        return render_not_found(request)
    d = ops.record_drill(db, user.email, copy_key)
    audit.record(db, "operator.restore_drill_recorded", request=request, actor=user, target=d.copy_key)
    db.commit()
    return _redirect("/ops#infrastructure", "Restore drill recorded for today.")


@router.post("/ops/test-error-report", include_in_schema=False)
def test_error_report(request: Request, user: User = WebUser, db: Session = SessionDep):
    """Send one test report to Sentry, to check SENTRY_DSN after setting it (docs/error-reports.md)."""
    if ops.access(user) != "open":
        return render_not_found(request)
    if not error_reports.send_test("app"):
        return _redirect("/ops#infrastructure", "Error reports are off: set SENTRY_DSN first.")
    audit.record(db, "operator.test_error_report", request=request, actor=user)
    db.commit()
    return _redirect("/ops#infrastructure", "Sent a test error report. In Sentry it shows under Issues as "
                     "\"RuntimeError: Vaundro test error report\".")

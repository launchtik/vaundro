"""Audit log: who did what, when, from where.

Records sign-ins (including failed and blocked ones) and owner/admin actions:
account creation and deletion, password changes, API tokens, invites, role
changes, member removal, AI key changes, workspace exports and deletions. Who
opened which transcript is in a separate log (app/access_log.py). Rows go into ``audit_events``, which the
database keeps append-only (no updates; deletes only after a year).

``record`` only adds the row to the session; the caller's commit saves it
together with the change it describes. Never put secrets in ``details``.
"""
import uuid

from fastapi import Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditEvent, User, WorkspaceMember

# Account-level events (no workspace) that a workspace owner also sees for their members.
MEMBER_ACCOUNT_ACTIONS = ("login.success", "login.failed", "login.blocked", "account.password_changed",
                          "account.password_reset", "account.password_reset_by_email",
                          "account.password_reset_requested", "account.sessions_ended", "account.session_ended",
                          "account.2fa_enabled", "account.2fa_disabled", "account.2fa_reset", "account.2fa_code_wrong",
                          "account.recovery_codes_created", "account.recovery_code_used",
                          "token.created",
                          "token.revoked")

LABELS = {
    "account.created": "Account created",
    "login.success": "Signed in",
    "login.failed": "Failed sign-in",
    "login.blocked": "Sign-in blocked after too many failures",
    "logout": "Signed out",
    "account.password_changed": "Password changed",
    "account.password_reset": "Password reset by an administrator",
    "account.password_reset_requested": "Password reset link sent by email",
    "account.password_reset_by_email": "Password reset with an emailed link",
    "account.email_confirmed": "Email address confirmed",
    "account.terms_accepted": "Agreed to the terms",
    "account.sessions_ended": "Signed out of all other devices",
    "account.session_ended": "Signed out another device",
    "account.2fa_enabled": "Turned on two-factor sign-in",
    "account.2fa_disabled": "Turned off two-factor sign-in",
    "account.2fa_reset": "Two-factor sign-in turned off by the server admin",
    "account.2fa_code_wrong": "Wrong two-factor code",
    "account.recovery_codes_created": "Made new recovery codes",
    "account.recovery_code_used": "Used a recovery code",
    "token.created": "API token created",
    "token.revoked": "API token revoked",
    "workspace.created": "Workspace created",
    "workspace.deleted": "Workspace deleted",
    "workspace.exported": "Workspace exported",
    "workspace.two_factor_required": "Two-factor sign-in required",
    "workspace.two_factor_not_required": "Two-factor sign-in no longer required",
    "workspace.email_domains_changed": "Email domains that may join changed",
    "webhook.created": "Webhook address added",
    "webhook.changed": "Webhook address changed",
    "webhook.turned_on": "Webhook address turned on",
    "webhook.turned_off": "Webhook address turned off",
    "webhook.auto_disabled": "Webhook address turned off after failed deliveries",
    "webhook.secret_replaced": "Webhook signing secret replaced",
    "webhook.deleted": "Webhook address removed",
    "webhook.test_sent": "Webhook test sent",
    "service_account.created": "Service account added",
    "service_account.deleted": "Service account removed",
    "tag_rule.created": "Tagging rule added",
    "tag_rule.changed": "Tagging rule changed",
    "tag_rule.turned_on": "Tagging rule turned on",
    "tag_rule.turned_off": "Tagging rule turned off",
    "tag_rule.deleted": "Tagging rule deleted",
    "tag_rule.applied": "Tagging rule applied to existing highlights",
    "automations.changed": "Automations changed",
    "security_alerts.changed": "Security alerts changed",
    "org_ai_policy.changed": "Organization AI policy changed",
    "automations.turned_off": "Automation turned off",
    "report.published": "Report marked published",
    "report.unpublished": "Report no longer marked published",
    "report.approved": "Report approved for publishing",
    "report.approval_withdrawn": "Report approval withdrawn",
    "report.review_reset": "Report sent back to review after a change",
    "report_settings.changed": "Report branding or approval settings changed",
    "account.deleted": "Account deleted",
    "member.added": "Member added",
    "member.role_changed": "Role changed",
    "member.removed": "Member removed",
    "member.left": "Member left",
    "org_admin.added": "Organization admin added",
    "org_admin.removed": "Organization admin removed",
    "org_template.saved": "Organization template saved",
    "org_template.applied": "Organization template applied",
    "org_template.deleted": "Organization template deleted",
    "invite.created": "Invite link created",
    "invite.revoked": "Invite link revoked",
    "invite.accepted": "Invite accepted",
    "ai_settings.saved": "AI settings saved",
    "ai_key.saved": "AI key saved",
    "ai_key.removed": "AI key removed",
    "project.deleted": "Project deleted",
    "project.made_private": "Project made private",
    "project.made_shared": "Project opened to the whole workspace",
    "project.person_added": "Person added to a private project",
    "project.person_removed": "Person removed from a private project",
    "transcript.deleted": "Transcript deleted",
    "transcript.redacted": "Sensitive details redacted from an interview",
    "redaction.rules_changed": "Redaction rules changed",
    "highlight.deleted": "Highlight deleted",
    "tag.deleted": "Tag deleted",
    "report.deleted": "Report deleted",
    "decision.deleted": "Decision note deleted",
    "comment.deleted": "Comment deleted by a workspace owner",
    "bin.restored": "Restored from the recycle bin",
    "bin.deleted_forever": "Deleted for good from the recycle bin",
    "bin.emptied": "Recycle bin emptied",
    "bin.expired": "Recycle bin items deleted after their time ran out",
    "report.version_restored": "Report version restored",
    "decision.version_restored": "Decision note version restored",
    "billing.checkout_started": "Checkout started",
    "billing.changed": "Plan or payment status changed",
    "billing.notice_sent": "Billing email sent to the owners",
    "workspace.email_settings": "Email settings changed (digest, quotes in emails)",
    "billing.workspace_added": "Workspace added to a plan",
    "billing.workspace_chosen": "Workspace chosen for the plan",
    "billing.workspace_uncovered": "Plan moved to another workspace",
    "member.paused": "Editor paused after a plan change",
    "member.restored": "Paused editor's role given back",
    "log.exported": "Log downloaded as CSV",
    "operator.dashboard_opened": "Operator dashboard opened",
    "operator.support_queue_opened": "Support queue opened",
    "operator.support_templates_opened": "Support reply templates opened",
    "operator.restore_drill_recorded": "Restore drill recorded",
    "operator.test_error_report": "Test error report sent",
}


def record(db: Session, action: str, *, request: Request | None = None, actor: User | None = None,
           actor_email: str | None = None, workspace_id: uuid.UUID | None = None, target: str | None = None,
           ip: str | None = None, **details) -> AuditEvent:
    if request is not None:
        if actor is None:
            actor = getattr(request.state, "user", None)
        if ip is None and request.client:
            ip = request.client.host
        if request.url.path.startswith("/api/"):
            details.setdefault("via", "API token" if request.headers.get("authorization") else "API")
    ev = AuditEvent(action=action, workspace_id=workspace_id, actor_id=actor.id if actor else None,
                    actor_email=actor.email if actor else actor_email, target=target, ip=ip or None,
                    details={k: v for k, v in details.items() if v is not None})
    if get_settings().demo_mode:  # as access_log: rows nobody can delete for a year, of throwaway demo copies
        return ev
    db.add(ev)
    from app import audit_stream  # imported here: it imports this module
    audit_stream.queue(db, ev)
    return ev


def for_workspace(db: Session, workspace_id: uuid.UUID, limit: int = 100, before: int | None = None,
                  filt=None) -> list[AuditEvent]:
    """Events in a workspace plus sign-in and account events of its current members, newest first.
    ``filt`` is an app.log_tools.LogFilter (what = an action key)."""
    members = select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
    q = select(AuditEvent).where(or_(
        AuditEvent.workspace_id == workspace_id,
        (AuditEvent.workspace_id.is_(None) & AuditEvent.actor_id.in_(members)
         & AuditEvent.action.in_(MEMBER_ACCOUNT_ACTIONS))))
    if before is not None:
        q = q.where(AuditEvent.id < before)
    if filt is not None:
        q = filt.apply(q, AuditEvent, AuditEvent.action)
    return list(db.scalars(q.order_by(AuditEvent.id.desc()).limit(limit)).all())


def label(action: str) -> str:
    return LABELS.get(action, action)


def preview(text: str | None, n: int = 80) -> str:
    """A short, single-line excerpt of a deleted quote, so the log says which one it was."""
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"

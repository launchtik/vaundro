"""Security alerts to a workspace's owners (master plan step 79, plan feature ``security_alerts``, Business).

Five kinds of unusual access, each an inbox line (kind ``security``) and an email for every owner:

- many interview views (``transcript_views``, not counting exports) or workspace exports (``audit_events``
  ``workspace.exported``) by one person in a short time: fires once when the count reaches the threshold, then not
  again for that person until the window has passed;
- a new API token (``token.created``), two-factor sign-in turned off (``account.2fa_disabled``/``2fa_reset``) and a
  sign-in from a device the person hasn't signed in from before (``login.success`` with ``device``), told to the
  owners of every workspace the person is in;
- a member added (``member.added``, ``invite.accepted``) whose email domain isn't one the owners expect.

Built only from rows the audit and access logs already write: a session hook reads the new rows of each commit, so
nothing new about people is tracked. Owners set the thresholds at ``/w/{slug}/security-alerts``
(``security_alert_settings``; no row means the defaults). Not in the demo.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import event as sa_event
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import billing
from app.config import get_settings
from app.models import (AuditEvent, Notification, SecurityAlert, SecurityAlertSettings, TranscriptView, User,
                        Workspace, WorkspaceMember)

FEATURE = "security_alerts"
DEVICE_MEMORY = timedelta(days=180)  # a device not signed in from for this long counts as new again
LIMITS = {"view_limit": (5, 10000), "view_minutes": (5, 1440), "export_limit": (1, 100), "export_hours": (1, 168)}
DEFAULTS = {"turned_on": True, "view_limit": 50, "view_minutes": 60, "export_limit": 3, "export_hours": 24,
            "domains": None}

KINDS = {
    "many_views": "Many interviews opened",
    "many_exports": "Many workspace exports",
    "new_token": "New API token",
    "new_device": "Sign-in from a new device",
    "two_factor_off": "Two-factor sign-in turned off",
    "outside_domain": "Member from outside your domains",
}
ACCOUNT_ACTIONS = {"token.created": "new_token", "account.2fa_disabled": "two_factor_off",
                   "account.2fa_reset": "two_factor_off", "login.success": "new_device"}
JOIN_ACTIONS = ("member.added", "invite.accepted")


class SettingsError(ValueError):
    pass


def settings(db: Session, workspace_id: uuid.UUID) -> SecurityAlertSettings:
    """The workspace's settings, or an unsaved row with the defaults."""
    return db.get(SecurityAlertSettings, workspace_id) or SecurityAlertSettings(workspace_id=workspace_id, **DEFAULTS)


def save(db: Session, ws: Workspace, user: User, form: dict) -> list[str]:
    """Save the owners' form. Returns the changes in words (empty when nothing changed)."""
    from app import workspace_rules
    row = db.get(SecurityAlertSettings, ws.id) or SecurityAlertSettings(workspace_id=ws.id, **DEFAULTS)
    new = {"turned_on": form.get("turned_on") == "on"}
    for key, (low, high) in LIMITS.items():
        try:
            n = int((form.get(key) or "").strip())
        except ValueError:
            raise SettingsError("Enter whole numbers for the limits.")
        if not low <= n <= high:
            raise SettingsError(f"Keep each limit between the numbers shown ({low} to {high:,}).")
        new[key] = n
    try:
        new["domains"] = " ".join(workspace_rules.parse_domains(form.get("domains") or "")) or None
    except ValueError as e:
        raise SettingsError(str(e))
    changes = [f"{k}: {getattr(row, k)} → {v}" for k, v in new.items() if getattr(row, k) != v]
    if changes:
        for k, v in new.items():
            setattr(row, k, v)
        row.updated_by = user.id
        db.add(row)
    return changes


def expected_domains(ws: Workspace, s: SecurityAlertSettings) -> list[str]:
    """The owners' own list, else the workspace's sign-in rule. Empty: any domain is expected."""
    return (s.domains or ws.email_domains or "").split()


# --- raising alerts ------------------------------------------------------------------------------------------------

def _owners(db: Session, ws_id: uuid.UUID) -> list[User]:
    return list(db.scalars(select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == ws_id, WorkspaceMember.role == "owner")))


def _active(db: Session, ws: Workspace) -> SecurityAlertSettings | None:
    s = settings(db, ws.id)
    return s if s.turned_on and billing.allows(db, ws, FEATURE) else None


def _recent(db: Session, ws_id: uuid.UUID, kind: str, person_id: uuid.UUID, window: timedelta) -> bool:
    return db.scalar(select(SecurityAlert.id).where(
        SecurityAlert.workspace_id == ws_id, SecurityAlert.kind == kind, SecurityAlert.person_id == person_id,
        SecurityAlert.created_at > func.now() - window).limit(1)) is not None


def raise_alert(db: Session, ws: Workspace, kind: str, person_id: uuid.UUID | None, person_email: str | None,
                **details) -> SecurityAlert:
    """Add the alert, an inbox line for each owner, and queue their emails. The caller's commit saves them."""
    a = SecurityAlert(workspace_id=ws.id, kind=kind, person_id=person_id, person_email=person_email,
                      details={k: v for k, v in details.items() if v is not None})
    db.add(a)
    db.flush()
    from app import mail, workspace_rules
    for owner in _owners(db, ws.id):
        db.add(Notification(user_id=owner.id, kind="security", alert_id=a.id, actor_id=person_id))
        if mail.enabled() and owner.email_confirmed_at is not None and not workspace_rules.closed_to(ws, owner):
            mail.queue(db, owner.email, f"Security alert in {ws.name}: {KINDS[kind]}", _email(ws, a, owner))
    return a


def describe(a: SecurityAlert) -> str:
    who = a.person_email or "A former member"
    d = a.details or {}
    return {
        "many_views": f"{who} opened {d.get('count')} interviews in {d.get('minutes')} minutes",
        "many_exports": f"{who} exported the workspace {d.get('count')} times in {d.get('hours')} hours",
        "new_token": f"{who} made a new API token{' with write access' if d.get('scope') == 'write' else ''}",
        "new_device": f"{who} signed in from a new device ({d.get('device', 'unknown')})",
        "two_factor_off": f"Two-factor sign-in was turned off for {who}",
        "outside_domain": f"{who} joined, and their email domain isn't one you expect",
    }[a.kind]


def _email(ws: Workspace, a: SecurityAlert, owner: User) -> str:
    from app import mail
    return f"""Hi {owner.name or ''},

{describe(a)}, in {ws.name}.

If you expected this, there's nothing to do. If not, check the activity log and the member list:
{mail.link(f"/w/{ws.slug}/security-alerts")}

You get this because you own {ws.name}. Owners can change the limits or turn these alerts off on that page.
""".replace("Hi ,", "Hi,")


def _check_view(db: Session, v: TranscriptView) -> None:
    if v.actor_id is None or v.via == "export":
        return
    ws = db.get(Workspace, v.workspace_id)
    s = ws and _active(db, ws)
    if not s:
        return
    window = timedelta(minutes=s.view_minutes)
    n = db.scalar(select(func.count()).select_from(TranscriptView).where(
        TranscriptView.workspace_id == ws.id, TranscriptView.actor_id == v.actor_id, TranscriptView.via != "export",
        TranscriptView.created_at > func.now() - window))
    if n >= s.view_limit and not _recent(db, ws.id, "many_views", v.actor_id, window):
        raise_alert(db, ws, "many_views", v.actor_id, v.actor_email, count=n, minutes=s.view_minutes)


def _check_export(db: Session, ev: AuditEvent) -> None:
    ws = db.get(Workspace, ev.workspace_id)
    s = ws and ev.actor_id and _active(db, ws)
    if not s:
        return
    window = timedelta(hours=s.export_hours)
    n = db.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.workspace_id == ws.id, AuditEvent.actor_id == ev.actor_id, AuditEvent.action == "workspace.exported",
        AuditEvent.created_at > func.now() - window))
    if n >= s.export_limit and not _recent(db, ws.id, "many_exports", ev.actor_id, window):
        raise_alert(db, ws, "many_exports", ev.actor_id, ev.actor_email, count=n, hours=s.export_hours)


def _new_device(db: Session, ev: AuditEvent) -> bool:
    """A sign-in whose device the person hasn't signed in from in DEVICE_MEMORY. Not their first sign-in, and not
    before the log knew devices (sign-ins from before 0051 carry none)."""
    device = (ev.details or {}).get("device")
    if not device or ev.actor_id is None:
        return False
    earlier = (select(AuditEvent.details["device"].astext).where(
        AuditEvent.actor_id == ev.actor_id, AuditEvent.action == "login.success", AuditEvent.id != ev.id,
        AuditEvent.details.has_key("device"), AuditEvent.created_at > func.now() - DEVICE_MEMORY))
    seen = set(db.scalars(earlier))
    return bool(seen) and device not in seen


def _check_account(db: Session, ev: AuditEvent) -> None:
    kind = ACCOUNT_ACTIONS[ev.action]
    if ev.actor_id is None or (kind == "new_device" and not _new_device(db, ev)):
        return
    if ev.action == "account.2fa_reset":  # the server admin did it; the person is the target
        person = db.scalar(select(User).where(User.email == ev.target)) if ev.target else None
    else:
        person = db.get(User, ev.actor_id)
    if person is None:
        return
    ws_ids = db.scalars(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == person.id))
    for ws in db.scalars(select(Workspace).where(Workspace.id.in_(list(ws_ids)))):
        if _active(db, ws):
            raise_alert(db, ws, kind, person.id, person.email, device=(ev.details or {}).get("device"),
                        scope=(ev.details or {}).get("scope"))


def _check_join(db: Session, ev: AuditEvent) -> None:
    from app import workspace_rules
    ws = db.get(Workspace, ev.workspace_id)
    s = ws and ev.target and _active(db, ws)
    if not s:
        return
    domains = expected_domains(ws, s)
    domain = workspace_rules.email_domain(ev.target)
    if domains and domain not in domains:
        person = db.scalar(select(User).where(User.email == ev.target))
        raise_alert(db, ws, "outside_domain", person.id if person else None, ev.target, domain=domain)


def check(db: Session, rows: list) -> None:
    """Raise the alerts the new log rows call for. Called by the session hook below; tests may call it too."""
    for r in rows:
        if isinstance(r, TranscriptView):
            _check_view(db, r)
        elif r.action == "workspace.exported" and r.workspace_id:
            _check_export(db, r)
        elif r.action in ACCOUNT_ACTIONS:
            _check_account(db, r)
        elif r.action in JOIN_ACTIONS and r.workspace_id:
            _check_join(db, r)


@sa_event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _ctx) -> None:
    rows = [o for o in session.new if isinstance(o, (AuditEvent, TranscriptView))]
    if rows:
        session.info.setdefault("security_pending", []).extend(rows)


@sa_event.listens_for(Session, "before_commit")
def _before_commit(session: Session) -> None:
    if session.new:
        session.flush()  # so this commit's log rows are counted
    rows = session.info.pop("security_pending", None)
    if rows and not get_settings().demo_mode:
        with session.no_autoflush:
            check(session, rows)


@sa_event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop("security_pending", None)


# --- the inbox and the owners' page -------------------------------------------------------------------------------

def note_parts(db: Session, n: Notification) -> tuple[str, str, str]:
    """(text, where, url) of a security inbox line."""
    a = db.get(SecurityAlert, n.alert_id)
    ws = db.get(Workspace, a.workspace_id)
    return f"Security alert: {describe(a)}", ws.name, f"/w/{ws.slug}/security-alerts#a-{a.id}"


def recent(db: Session, ws_id: uuid.UUID, limit: int = 50) -> list[SecurityAlert]:
    return list(db.scalars(select(SecurityAlert).where(SecurityAlert.workspace_id == ws_id)
                           .order_by(SecurityAlert.created_at.desc()).limit(limit)))

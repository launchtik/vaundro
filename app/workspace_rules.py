"""Sign-in rules an owner sets for their workspace (master plan step 26).

- Require two-factor sign-in (``Workspace.require_two_factor``): a member without two-factor sign-in on keeps
  their membership, but the workspace is closed to them, in the browser, the API and MCP alike, until they turn
  it on (see ``auth.role_in``). An owner can turn the rule on only with two-factor sign-in on themselves, so
  turning it on never locks out the owner doing it, and an owner of such a workspace can't turn their own
  two-factor sign-in off while the rule is on.
- Email domains (``Workspace.email_domains``): only addresses at these domains can join, by an invite link or
  by an owner adding an existing account. People already in the workspace stay; the settings page lists anyone
  outside the domains so an owner can decide. A domain matches exactly: ``example.com`` doesn't match
  ``mail.example.com``. The server's command line (``vaundro add-member``) is not held to the rule.

On the hosted service both are the plan feature ``workspace_rules`` (Team and Business). As with every gated
feature, a plan that ends only stops an owner from turning a rule on or changing the domains: rules already on
stay on, and an owner can always turn them off.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User, Workspace, WorkspaceMember

MAX_DOMAINS = 20
_DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def parse_domains(text: str) -> list[str]:
    """Domains from what an owner typed (commas, spaces or new lines between them). Raises ValueError."""
    out: list[str] = []
    for part in re.split(r"[\s,;]+", (text or "").strip().lower()):
        part = part.strip().lstrip("@").rstrip(".")
        if not part:
            continue
        if "@" in part or not _DOMAIN.match(part):
            raise ValueError(f"{part[:80]} isn't an email domain. Type domains like example.com, one per line.")
        if part not in out:
            out.append(part)
    if len(out) > MAX_DOMAINS:
        raise ValueError(f"That's {len(out)} domains. A workspace can list up to {MAX_DOMAINS}.")
    return out


def domains(ws: Workspace) -> list[str]:
    return (ws.email_domains or "").split()


def email_domain(email: str) -> str:
    return (email or "").rpartition("@")[2].strip().lower()


def domain_allowed(ws: Workspace, email: str) -> bool:
    allowed = domains(ws)
    return not allowed or email_domain(email) in allowed


def join_problem(ws: Workspace | None, email: str) -> str | None:
    """Why someone with this address can't join ``ws`` (None if they can)."""
    if ws is None or domain_allowed(ws, email):
        return None
    allowed = domains(ws)
    listed = allowed[0] if len(allowed) == 1 else ", ".join(allowed[:-1]) + " or " + allowed[-1]
    return f"{ws.name} only takes people with an email address at {listed}."


def closed_to(ws: Workspace | None, user: User | None) -> bool:
    """True when the workspace requires two-factor sign-in and the user hasn't turned it on. Anything sent to the
    user outside a request (emails, digests) checks this, since role_in only guards pages and the API."""
    return ws is not None and user is not None and ws.require_two_factor and user.totp_enabled_at is None


def _members(db: Session, ws: Workspace) -> list[tuple[User, str]]:
    return list(db.execute(select(User, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                           .where(WorkspaceMember.workspace_id == ws.id).order_by(User.email)).all())


def members_without_two_factor(db: Session, ws: Workspace) -> list[tuple[User, str]]:
    return [(u, role) for u, role in _members(db, ws) if u.totp_enabled_at is None]


def members_outside_domains(db: Session, ws: Workspace) -> list[tuple[User, str]]:
    if not domains(ws):
        return []
    return [(u, role) for u, role in _members(db, ws) if not domain_allowed(ws, u.email)]


def owned_requiring_two_factor(db: Session, user: User) -> list[Workspace]:
    """Workspaces this user owns that require two-factor sign-in (they can't turn theirs off while these do)."""
    return list(db.scalars(select(Workspace).join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                           .where(WorkspaceMember.user_id == user.id, WorkspaceMember.role == "owner",
                                  Workspace.require_two_factor.is_(True)).order_by(Workspace.name)))


def requiring_two_factor(db: Session, user: User) -> list[Workspace]:
    """Every workspace this user is in that requires two-factor sign-in."""
    return list(db.scalars(select(Workspace).join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                           .where(WorkspaceMember.user_id == user.id, Workspace.require_two_factor.is_(True))
                           .order_by(Workspace.name)))


def settings_context(request, db: Session, ws: Workspace, user: User) -> dict:
    """What the workspace settings page shows in its "Sign-in rules" section."""
    from app import billing, two_factor  # imported here: billing and two_factor sit above this module
    st = getattr(request.state, "plan_state", None)
    return dict(rules_allowed=billing.allows(db, ws, "workspace_rules", st),
                rules_problem=billing.feature_problem(db, ws, "workspace_rules", st),
                rules_tf_possible=two_factor.can_set_up(), rules_you_have_tf=two_factor.is_on(user),
                rules_without_tf=members_without_two_factor(db, ws), rules_outside=members_outside_domains(db, ws),
                rules_domains="\n".join(domains(ws)))

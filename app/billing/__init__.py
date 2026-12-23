"""Hosted plans: what each workspace may do, from its Polar subscription.

Everything here is switched off unless HOSTED=true. Self-hosted installs (and the
public demo) get ``PlanState.unlimited()`` for every workspace: no limits, no
banners, no billing pages.

When hosted, each workspace is paid for by one subscription (``workspaces.billing_subscription_id``).
The limits match the pricing on vaundro.com:

    Plan      Monthly  Launch (monthly, 12 months)  Yearly   Launch (yearly, first year)  Limits
    Starter   $29      $19                          $290     $190                         1 workspace, 3 editors
    Team      $89      $59                          $890     $590                         1 workspace, any number of editors
    Business  $199     $149                         $1,990   $1,490                       up to 5 workspaces, any number of editors

The launch offer is a Polar discount on each plan's products: on a monthly plan for its first
LAUNCH_MONTHS months (POLAR_LAUNCH_DISCOUNT_*), on a yearly plan for its first year
(POLAR_LAUNCH_DISCOUNT_*_YEARLY). A subscription that used one is a "founding customer" subscription;
after the launch period it pays the regular price. LAUNCH_OFFER_LIMIT (server setting) caps how many
founding subscriptions there can be, monthly and yearly together. New workspaces get HOSTED_TRIAL_DAYS free first (14 by default).

"Editors" means everyone who can change research: owners and editors. Viewers (read-only
members) are free on every plan and never count toward a limit (FREE_VIEWERS below).

Beyond editors and workspaces, plans differ in transcription hours a month, API and MCP requests a minute,
support reply times, and a few features (FEATURES below). ``allows()`` and ``require()`` are the one place that
decides whether a workspace's plan includes a feature; like everything here, they allow everything when
HOSTED is off, so self-hosted installs get every feature with no limits. The numbers were decided on
16 Dec 2026 (the Plan limits doc); the site's pricing table gets them before hosted plans open.

A workspace that has no working plan, or has more editors than its plan allows,
becomes read-only: people can still sign in, read, search, export and delete,
and owners can still manage members and billing. Nothing is ever deleted because
of billing. After a move to a smaller plan an owner chooses which editors stay active (the others are
viewers until there is room), and the payer chooses which workspaces the plan covers ("choices after a
plan change" below).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BillingSubscription, User, Workspace, WorkspaceInvite, WorkspaceMember


@dataclass(frozen=True)
class Feature:
    key: str
    name: str        # starts a sentence: "Private projects are on the Team and Business plans."
    plural: bool     # "are" rather than "is" after the name
    built: bool = False  # shown on Billing only once it exists, so a plan never lists something not there yet


# Gating a feature must never weaken privacy: when a plan ends or changes, only *using* the feature is refused
# (making a new private project, say); what it already protects stays protected.
#
# Features that only some hosted plans include. Everything else (AI on your own key, MCP, importers, roles,
# audit and access logs, export, deletion) is on every plan. A feature listed here may not be built yet:
# it is listed so the plan it belongs to is decided in one place, and ``require()`` is called where it is built.
FEATURES: dict[str, Feature] = {f.key: f for f in (
    Feature("log_tools", "Filters and CSV export for the activity and access logs", True, built=True),
    Feature("private_projects", "Private projects", True, built=True),
    Feature("decision_tracking", "Decision tracking (owners, the Implemented status, new evidence)", False,
            built=True),
    Feature("cross_project_ai", "AI questions across projects", True, built=True),
    Feature("comments", "Comments and @mentions", True, built=True),
    Feature("evidence_ai", "AI evidence comparison and contradiction flags", True, built=True),
    Feature("version_history", "Version history for reports, decision notes, interviews and tags", False, built=True),
    Feature("scheduled_exports", "Scheduled workspace exports", True, built=True),
    Feature("digest", "The weekly research digest", False, built=True),
    Feature("workspace_rules", "Sign-in rules (required two-factor sign-in, allowed email domains)", True, built=True),
    Feature("webhooks", "Webhooks", True, built=True),
    Feature("tagging_rules", "Tagging rules", True, built=True),
    Feature("report_templates", "Your own report templates", True, built=True),
    Feature("report_sharing", "Sharing reports outside the workspace (links with a password, expiry and view log)",
            False, built=True),
    Feature("report_branding", "Branded reports (your logo, colour and footer on PDFs and shared pages)", True,
            built=True),
    Feature("report_approval", "Approval before a report is published or shared", False, built=True),
    Feature("client_portals", "Client portals (publish reports to a client's people, who can comment)", True,
            built=True),
    Feature("collections", "Shared research collections", True, built=True),
    Feature("ai_history", "The shared AI history", False, built=True),
    Feature("ai_instructions", "Custom AI instructions", True, built=True),
    Feature("question_templates", "Your own research question templates", True, built=True),
    Feature("redaction_terms", "Your own terms in sensitive information redaction", True, built=True),
    Feature("redaction_rules", "Workspace redaction rules (terms for every interview, reminders)", True, built=True),
    Feature("automations", "Predefined automations", True, built=True),
    Feature("integrations", "Integrations (Slack, scheduled reports, Notion, Google Drive)", True, built=True),
    Feature("org_admin", "Organization admin across workspaces", False, built=True),
    Feature("org_templates", "Organization templates (tags, question and report templates for every workspace)", True,
            built=True),
    Feature("sso", "Single sign-on and SCIM", False),
    Feature("retention", "Retention rules", True, built=True),
    Feature("audit_streaming", "Audit log streaming", False, built=True),
    Feature("service_accounts", "Service accounts", True, built=True),
    Feature("custom_roles", "Custom roles", True, built=True),
    Feature("project_permissions", "Different roles on one project", True, built=True),
    Feature("security_alerts", "Security alerts to owners (unusual views and exports, new tokens and devices)", True,
            built=True),
    Feature("ai_governance", "Organization AI policies (approved providers and servers, shared instructions)", True, built=True),
)}
TEAM_FEATURES = frozenset({"log_tools", "private_projects", "decision_tracking", "cross_project_ai",
                           "comments", "evidence_ai",
                           "version_history", "digest", "workspace_rules", "webhooks", "tagging_rules",
                           "report_templates", "report_sharing", "collections", "ai_history", "ai_instructions",
                           "question_templates", "scheduled_exports", "redaction_terms", "automations",
                           "integrations", "project_permissions"})
BUSINESS_FEATURES = TEAM_FEATURES | {"org_admin", "org_templates", "sso", "retention", "audit_streaming", "service_accounts",
                                     "custom_roles", "redaction_rules", "security_alerts", "ai_governance",
                                     "report_branding", "report_approval", "client_portals"}


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    price_usd: int            # a month, regular price
    launch_usd: int           # a month, launch offer for founding customers (first LAUNCH_MONTHS months)
    yearly_usd: int           # a year
    launch_yearly_usd: int    # the first year of a yearly plan, launch offer for founding customers
    max_members: int | None   # editors (owners + editors) allowed; None = any number. Viewers never count.
    max_workspaces: int
    blurb: str
    transcription_hours: int = 0     # a month; Business shares its hours across its workspaces
    api_per_minute: int = 0          # API and MCP requests a minute, per token (abuse protection)
    support_days: int = 0            # email reply within this many Korean business days
    features: frozenset[str] = frozenset()


PLANS: dict[str, Plan] = {
    "starter": Plan("starter", "Starter", 29, 19, 290, 190, 3, 1, "For a founder or a small research team",
                    transcription_hours=10, api_per_minute=60, support_days=3),
    "team": Plan("team", "Team", 89, 59, 890, 590, None, 1, "For a product team sharing research",
                 transcription_hours=40, api_per_minute=120, support_days=2, features=TEAM_FEATURES),
    "business": Plan("business", "Business", 199, 149, 1990, 1490, None, 5, "For research across several products",
                     transcription_hours=150, api_per_minute=300, support_days=1, features=BUSINESS_FEATURES),
}
assert all(f in FEATURES for p in PLANS.values() for f in p.features)
LAUNCH_MONTHS = 12  # how long a founding customer pays the launch price (decided 14 Dec 2026; yearly: the first year, 15 Dec)
INTERVALS = ("month", "year")
# Plan prices and limits live only here and in the site's pricing table (site/index.html); change both together.
# FREE_VIEWERS: when True, read-only members (role "viewer") and viewer invite links don't count toward
# a plan's limit, so stakeholders can read research without a paid seat. On since 13 Dec 2026 (the
# maintainer's decision); the site's pricing table says "unlimited free viewers" on every plan.
FREE_VIEWERS = True

# What a new workspace can do during HOSTED_TRIAL_DAYS (14 by default; 0 turns the trial off).
# Team limits, but only 2 transcription hours, so a trial isn't a free transcription service.
TRIAL = Plan("trial", "Trial", 0, 0, 0, 0, None, 1, "Free trial", transcription_hours=2, api_per_minute=120,
             support_days=2, features=TEAM_FEATURES)

# Polar subscription statuses that pay for the workspace. past_due is a failed payment that
# Polar is still retrying: the workspace keeps working, with a warning, until Polar gives up
# (the subscription then becomes canceled or unpaid).
PAID_STATUSES = {"active", "trialing"}
GRACE_STATUSES = {"past_due"}
# A checkout whose first payment hasn't gone through (or never will). It never paid for anything, so it
# neither ends a free trial nor counts as a plan that ended: the workspace is treated as having no plan yet.
NEVER_STARTED_STATUSES = {"incomplete", "incomplete_expired"}


class PlanLocked(Exception):
    """A write to a workspace that is read-only because of its plan. main.py turns it into a 402 or a redirect."""

    def __init__(self, ws: Workspace, message: str):
        super().__init__(message)
        self.ws, self.message = ws, message


class FeatureLocked(Exception):
    """A feature the workspace's plan doesn't include. main.py turns it into a 402 or a page with the reason."""

    def __init__(self, ws: Workspace, feature: str, message: str):
        super().__init__(message)
        self.ws, self.feature, self.message = ws, feature, message


def enabled() -> bool:
    s = get_settings()
    return s.hosted and not s.demo_mode


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class PlanState:
    status: str  # unlimited | operator | active | ending | past_due | trial | none | lapsed | over_members | over_workspaces
    writable: bool
    plan: Plan | None = None
    subscription: BillingSubscription | None = None
    members: int = 0
    trial_ends: datetime | None = None
    message: str | None = None   # shown on every page of the workspace when set

    @classmethod
    def unlimited(cls) -> "PlanState":
        return cls("unlimited", True)

    @property
    def hosted(self) -> bool:
        return self.status != "unlimited"

    def allows(self, feature: str) -> bool:
        """Whether this workspace's plan includes ``feature`` (always, when not hosted)."""
        if feature not in FEATURES:
            raise KeyError(feature)
        if not self.hosted:
            return True
        # A plan that has ended, or that doesn't cover this workspace, includes nothing. Over the editor
        # limit, or with a failed payment Polar is still retrying, the plan's features stay.
        if self.plan is None or self.status in ("lapsed", "none", "over_workspaces"):
            return False
        return feature in self.plan.features


def member_count(db: Session, workspace_id: uuid.UUID) -> int:
    q = select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
    if FREE_VIEWERS:
        q = q.where(WorkspaceMember.role != "viewer")
    return db.scalar(q) or 0


def open_invite_count(db: Session, workspace_id: uuid.UUID) -> int:
    q = select(func.count()).select_from(WorkspaceInvite).where(
        WorkspaceInvite.workspace_id == workspace_id, WorkspaceInvite.accepted_at.is_(None),
        WorkspaceInvite.expires_at > now())
    if FREE_VIEWERS:
        q = q.where(WorkspaceInvite.role != "viewer")
    return db.scalar(q) or 0


def covered_workspace_ids(db: Session, sub: BillingSubscription) -> list[uuid.UUID]:
    """The workspaces a subscription pays for, up to the plan's limit: the ones its payer chose (the latest
    choice first, ``choose_covered``), then the oldest ones linked to it."""
    plan = PLANS.get(sub.plan)
    if plan is None:
        return []
    return list(db.scalars(select(Workspace.id).where(Workspace.billing_subscription_id == sub.id)
                           .order_by(Workspace.billing_chosen_at.desc().nulls_last(), Workspace.created_at,
                                     Workspace.id).limit(plan.max_workspaces)))


def subscription_pays(sub: BillingSubscription | None) -> bool:
    return sub is not None and sub.plan in PLANS and (sub.status in PAID_STATUSES or sub.status in GRACE_STATUSES)


def _date(d: datetime | None) -> str:
    return d.strftime("%-d %B %Y") if d else ""


def claim_trial(ws: Workspace, user) -> None:
    """A new workspace gets the free trial only if its maker hasn't had one: else a new workspace each fortnight,
    with the last one's export imported, would never need a plan."""
    if user.trial_used_at is not None:
        ws.trial = False
    else:
        user.trial_used_at = now()


def _operator_owned(db: Session, ws: Workspace) -> bool:
    from app.ops import operator_emails  # app.ops imports this module
    emails = operator_emails()
    return bool(emails) and db.scalar(
        select(func.count()).select_from(WorkspaceMember).join(User, User.id == WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == ws.id, WorkspaceMember.role == "owner",
            func.lower(User.email).in_(emails))) > 0


def state(db: Session, ws: Workspace) -> PlanState:
    """What this workspace may do right now."""
    if not enabled():
        return PlanState.unlimited()
    members = member_count(db, ws.id)
    sub = db.get(BillingSubscription, ws.billing_subscription_id) if ws.billing_subscription_id else None
    if sub is not None and sub.status in NEVER_STARTED_STATUSES:
        sub = None  # an unpaid checkout: the trial (or "no plan yet") goes on

    if subscription_pays(sub):
        plan = PLANS[sub.plan]
        if ws.id not in covered_workspace_ids(db, sub):
            covers = ("1 workspace, and an older one uses it" if plan.max_workspaces == 1 else
                      f"{plan.max_workspaces} workspaces, and older ones use them")
            st = PlanState("over_workspaces", False, plan, sub, members, message=(
                f"This workspace is read-only: the {plan.name} plan that pays for it covers {covers}. "
                "Everything is still here. The person who pays can choose this workspace instead under Billing, "
                "or an owner can pick a plan for it."))
        elif sub.status in GRACE_STATUSES:
            st = PlanState("past_due", True, plan, sub, members, message=(
                "The last payment for this workspace's plan didn't go through. Everything still works while "
                "Polar retries it; an owner can update the card under Billing."))
        elif sub.cancel_at_period_end:
            st = PlanState("ending", True, plan, sub, members, message=(
                f"This workspace's {plan.name} plan is cancelled and ends "
                f"{'on ' + _date(sub.current_period_end) if sub.current_period_end else 'at the end of the period'}. "
                "After that it becomes read-only; nothing is deleted."))
        else:
            st = PlanState("active", True, plan, sub, members)
    elif sub is not None:
        st = PlanState("lapsed", False, PLANS.get(sub.plan), sub, members, message=(
            "This workspace is read-only because its plan has ended. Everything is still here, and you can "
            "export it. An owner can pick a plan under Billing to make changes again."))
    elif _operator_owned(db, ws):
        # The operator's own workspaces (OPERATOR_EMAILS) never need a plan; Business limits, no hour cap.
        st = PlanState("operator", True, PLANS["business"], None, members)
    else:
        days = get_settings().hosted_trial_days
        ends = ws.created_at + timedelta(days=days) if days > 0 and ws.created_at and ws.trial else None
        if ends and now() < ends:
            st = PlanState("trial", True, TRIAL, None, members, trial_ends=ends, message=(
                f"Free trial until {_date(ends)}. An owner can pick a plan under Billing."))
        else:
            st = PlanState("none", False, None, None, members, message=(
                "This workspace doesn't have a plan yet, so it is read-only. An owner can pick one under Billing."))

    if st.writable and st.plan and st.plan.max_members is not None and members > st.plan.max_members:
        st.status, st.writable = "over_members", False
        st.message = (f"This workspace is read-only: it has {members} editors and the {st.plan.name} plan "
                      f"includes {st.plan.max_members}. An owner can choose which editors stay active under "
                      "Billing (the others become viewers until the plan has room), or change the plan.")
    return st


def check_writable(db: Session, ws: Workspace, st: PlanState | None = None) -> None:
    """Raise PlanLocked if research in this workspace can't be changed right now."""
    if not enabled():
        return
    st = st or state(db, ws)
    if not st.writable:
        raise PlanLocked(ws, st.message or "This workspace is read-only.")


def member_limit_problem(db: Session, ws: Workspace, *, counting_invites: bool = False,
                         role: str | None = None) -> str | None:
    """Why one more member with this role can't join (None if they can). Owners and editors count; viewers
    don't while FREE_VIEWERS is on. With counting_invites, open invite links count too."""
    if not enabled() or (FREE_VIEWERS and role == "viewer"):
        return None
    st = state(db, ws)
    if st.plan is None or st.status in ("lapsed", "none", "over_workspaces"):
        return "Pick a plan for this workspace before adding members."
    limit = st.plan.max_members
    if limit is None:
        return None
    taken = st.members + (open_invite_count(db, ws.id) if counting_invites else 0)
    if taken >= limit:
        extra = " (counting open invite links)" if counting_invites and st.members < limit else ""
        return (f"The {st.plan.name} plan includes {limit} editors and this workspace has {taken}{extra}. "
                "Add them as a viewer (viewers are free), make someone a viewer, revoke an invite link, "
                "or change the plan under Billing.")
    return None


def _products() -> list[tuple[str | None, str, str]]:
    s = get_settings()
    return [(s.polar_product_starter, "starter", "month"), (s.polar_product_team, "team", "month"),
            (s.polar_product_business, "business", "month"),
            (s.polar_product_starter_yearly, "starter", "year"), (s.polar_product_team_yearly, "team", "year"),
            (s.polar_product_business_yearly, "business", "year")]


def product_ids() -> dict[str, str]:
    """Polar product id -> plan key, for the products that are configured (monthly and yearly)."""
    return {pid: key for pid, key, _ in _products() if pid}


def product_interval(product_id: str | None) -> str | None:
    """Whether a Polar product is billed each "month" or each "year" (None if it isn't a Vaundro plan)."""
    return next((interval for pid, _, interval in _products() if pid and pid == product_id), None)


def product_for(plan_key: str, interval: str = "month") -> str | None:
    return next((pid for pid, key, iv in _products() if pid and key == plan_key and iv == interval), None)


def contact_only(plan_key: str) -> bool:
    """Whether ``plan_key`` is sold through a conversation (CONTACT_PLANS) rather than at checkout."""
    return plan_key in {k.strip() for k in get_settings().contact_plans.split(",") if k.strip()}


def configured() -> bool:
    """Whether this server can take payments (Polar token, webhook secret and the three monthly products set)."""
    s = get_settings()
    return bool(s.polar_access_token and s.polar_webhook_secret
                and all(product_for(k, "month") for k in PLANS))


def yearly_ready() -> bool:
    """Whether yearly plans can be bought (all three yearly products set)."""
    return configured() and all(product_for(k, "year") for k in PLANS)


def launch_discounts(interval: str = "month") -> dict[str, str]:
    """Plan key -> the Polar discount id of its launch offer for monthly or yearly billing, for the plans that have one set."""
    s = get_settings()
    if interval == "year":
        pairs = [("starter", s.polar_launch_discount_starter_yearly), ("team", s.polar_launch_discount_team_yearly),
                 ("business", s.polar_launch_discount_business_yearly)]
    else:
        pairs = [("starter", s.polar_launch_discount_starter), ("team", s.polar_launch_discount_team),
                 ("business", s.polar_launch_discount_business)]
    return {key: did for key, did in pairs if did}


def launch_discount_ids() -> set[str]:
    """Every launch offer discount id, monthly and yearly (a subscription with one is a founding customer)."""
    return set(launch_discounts("month").values()) | set(launch_discounts("year").values())


def founding_count(db: Session) -> int:
    """Subscriptions that ever used the launch offer (cancelled ones too: they took a place)."""
    return db.scalar(select(func.count()).select_from(BillingSubscription)
                     .where(BillingSubscription.founding.is_(True))) or 0


def launch_offer_open(db: Session, plan_key: str | None = None, interval: str = "month") -> bool:
    """Whether new checkouts at ``interval`` get the launch offer (for one plan, or for any plan).

    Monthly and yearly founding customers share one LAUNCH_OFFER_LIMIT."""
    discounts = launch_discounts(interval)
    if not discounts or (plan_key is not None and plan_key not in discounts):
        return False
    limit = get_settings().launch_offer_limit
    return limit is None or founding_count(db) < limit


def payer_leaving_problem(db: Session, ws: Workspace, member: User, *, self_: bool,
                          demoting: bool = False) -> str | None:
    """Why ``member`` can't leave ``ws``, be removed from it or stop being its owner: they pay for the plan
    that covers it, the plan will renew, and only its payer (as an owner) can manage or cancel it. Fine
    when they stay an owner of another workspace on the same plan, where they can still manage it."""
    if not enabled() or ws.billing_subscription_id is None:
        return None
    sub = db.get(BillingSubscription, ws.billing_subscription_id)
    if sub is None or sub.user_id != member.id or not subscription_pays(sub) or sub.cancel_at_period_end:
        return None
    elsewhere = db.scalar(select(func.count()).select_from(WorkspaceMember).join(
        Workspace, Workspace.id == WorkspaceMember.workspace_id).where(
        Workspace.billing_subscription_id == sub.id, Workspace.id != ws.id,
        WorkspaceMember.user_id == member.id, WorkspaceMember.role == "owner"))
    if elsewhere:
        return None
    plan = PLANS[sub.plan].name
    what = "stop being an owner" if demoting else "leave"
    if self_:
        return (f"You pay for this workspace's {plan} plan, and it will keep renewing. Only you can change or "
                f"cancel it, so cancel it under Billing (Manage billing) before you {what}.")
    return (f"{member.email} pays for this workspace's {plan} plan, and it will keep renewing. Only they can "
            f"change or cancel it, so they need to cancel it under Billing before they "
            f"{'stop being an owner' if demoting else 'are removed'}.")


# --- choices after a plan change ------------------------------------------------------------------
# A smaller plan never removes anyone or anything. When it includes fewer editors than the workspace has, an
# owner chooses who stays active and the others become viewers for now (``paused_role`` remembers what they
# were), and they get their role back when the plan has room again. When it covers fewer workspaces than
# are linked to it, the payer chooses which ones it covers and the others stay read-only, with nothing deleted.

def editors(db: Session, ws: Workspace) -> list[WorkspaceMember]:
    """The workspace's owners and editors (the people a plan's editor limit counts), oldest first."""
    return list(db.scalars(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == ws.id, WorkspaceMember.role != "viewer")
        .order_by(WorkspaceMember.created_at, WorkspaceMember.user_id)))


def must_stay_active(db: Session, ws: Workspace, actor: User) -> set[uuid.UUID]:
    """Who an owner can't pause: themselves (someone has to keep managing the workspace) and the person who
    pays for the plan, who needs to stay an owner to change or cancel it."""
    keep = {actor.id}
    sub = db.get(BillingSubscription, ws.billing_subscription_id) if ws.billing_subscription_id else None
    if sub is not None and sub.user_id is not None:
        m = db.get(WorkspaceMember, (ws.id, sub.user_id))
        if m is not None and m.role != "viewer":
            keep.add(sub.user_id)
    return keep


def active_choice_problem(db: Session, ws: Workspace, actor: User, keep: set[uuid.UUID],
                          st: PlanState | None = None) -> str | None:
    """Why keeping exactly ``keep`` active (and pausing the workspace's other owners and editors) isn't
    allowed, or None if it is."""
    st = st or state(db, ws)
    if st.status != "over_members" or st.plan is None or st.plan.max_members is None:
        return "This workspace's plan has room for everyone, so nobody needs to be paused."
    current = {m.user_id for m in editors(db, ws)}
    if not keep <= current:
        return "Pick from the workspace's current owners and editors."
    missing = must_stay_active(db, ws, actor) - keep
    if missing:
        return "You, and the person who pays for the plan, stay active."
    if len(keep) > st.plan.max_members:
        return (f"The {st.plan.name} plan includes {st.plan.max_members} editors, and you picked {len(keep)}. "
                "Pick fewer, or change the plan.")
    return None


def pause_others(db: Session, ws: Workspace, keep: set[uuid.UUID]) -> list[WorkspaceMember]:
    """Make the workspace's owners and editors outside ``keep`` viewers for now, remembering their role.
    They keep everything they could read, private projects included; they just can't change things. Call
    ``active_choice_problem`` first. The caller records the audit entries and commits."""
    paused = []
    for m in editors(db, ws):
        if m.user_id not in keep:
            m.paused_role, m.role = m.role, "viewer"
            paused.append(m)
    db.flush()
    return paused


def restore_paused(db: Session, ws: Workspace) -> list[WorkspaceMember]:
    """Give paused people their role back, the earliest members first, as far as the workspace's plan has
    room (all of them on a plan with any number of editors). Nothing happens while the workspace has no
    working plan. The caller records the audit entries and commits."""
    if not enabled():
        return []
    st = state(db, ws)
    if st.plan is None or st.status in ("lapsed", "none", "over_workspaces", "over_members"):
        return []
    room = None if st.plan.max_members is None else st.plan.max_members - st.members
    restored = []
    for m in db.scalars(select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id, WorkspaceMember.paused_role.is_not(None))
            .order_by(WorkspaceMember.created_at, WorkspaceMember.user_id)):
        if room is not None and len(restored) >= room:
            break
        if m.role == "viewer":
            m.role = m.paused_role
            restored.append(m)
        m.paused_role = None  # someone gave them a role by hand meanwhile: nothing to give back
    db.flush()
    return restored


def record_role_changes(db: Session, ws: Workspace, members: list[WorkspaceMember], *, paused: bool, **who) -> None:
    """Audit entries for people paused (``paused``) or given their role back, in ``ws``'s activity log.
    ``who`` is passed to audit.record (request and actor, or actor_email)."""
    from app import audit
    for m in members:
        if paused:
            audit.record(db, "member.paused", workspace_id=ws.id, target=m.user.email,
                         old_role=m.paused_role, new_role="viewer", **who)
        else:
            audit.record(db, "member.restored", workspace_id=ws.id, target=m.user.email, new_role=m.role, **who)


def choose_covered(db: Session, ws: Workspace) -> list[Workspace]:
    """Make ``ws`` one of the workspaces its plan covers (the person who pays chose it). Returns the
    workspaces the plan no longer covers because of the choice: they become read-only, with nothing
    deleted. The caller checks who may choose, records the audit entries and commits."""
    sub = db.get(BillingSubscription, ws.billing_subscription_id)
    before = set(covered_workspace_ids(db, sub))
    ws.billing_chosen_at = now()
    db.flush()
    after = set(covered_workspace_ids(db, sub))
    return list(db.scalars(select(Workspace).where(Workspace.id.in_(before - after)).order_by(Workspace.created_at)))


def subscriptions_with_room(db: Session, user_id: uuid.UUID) -> list[BillingSubscription]:
    """This person's paying subscriptions that cover fewer workspaces than their plan allows."""
    out = []
    for sub in db.scalars(select(BillingSubscription).where(BillingSubscription.user_id == user_id)
                          .order_by(BillingSubscription.created_at)):
        if not subscription_pays(sub):
            continue
        linked = db.scalar(select(func.count()).select_from(Workspace)
                           .where(Workspace.billing_subscription_id == sub.id)) or 0
        if linked < PLANS[sub.plan].max_workspaces:
            out.append(sub)
    return out


# --- features by plan ------------------------------------------------------------------------------

def built_features(plan: Plan) -> list[Feature]:
    """The plan's own features that exist today, for the Billing page."""
    return [f for f in FEATURES.values() if f.key in plan.features and f.built]


def cheapest_plan_with(feature: str) -> Plan | None:
    return next((p for p in sorted(PLANS.values(), key=lambda p: p.price_usd) if feature in p.features), None)


def plans_with(feature: str) -> list[Plan]:
    return [p for p in sorted(PLANS.values(), key=lambda p: p.price_usd) if feature in p.features]


def plans_label(feature: str) -> str:
    """ "the Team and Business plans", "the Business plan" """
    names = [p.name for p in plans_with(feature)]
    if not names:
        return "no plan"
    return f"the {names[0]} plan" if len(names) == 1 else f"the {', '.join(names[:-1])} and {names[-1]} plans"


def allows(db: Session, ws: Workspace, feature: str, st: PlanState | None = None) -> bool:
    """Whether ``ws``'s plan includes ``feature``. Always True when HOSTED is off (self-hosted, demo)."""
    if feature not in FEATURES:
        raise KeyError(feature)
    if not enabled():
        return True
    return (st or state(db, ws)).allows(feature)


def feature_problem(db: Session, ws: Workspace, feature: str, st: PlanState | None = None) -> str | None:
    """Why ``ws`` can't use ``feature`` (None if it can), in words for the page."""
    if allows(db, ws, feature, st):
        return None
    f = FEATURES[feature]
    return (f"{f.name} {'are' if f.plural else 'is'} on {plans_label(feature)}. "
            "A workspace owner can change the plan under Billing.")


def require(db: Session, ws: Workspace, feature: str, st: PlanState | None = None) -> None:
    """Raise FeatureLocked if ``ws``'s plan doesn't include ``feature``. Does nothing when HOSTED is off."""
    if problem := feature_problem(db, ws, feature, st):
        raise FeatureLocked(ws, feature, problem)

"""ORM models. The source of truth for the schema is migrations/versions/*.py.

Search columns (`search`) are GENERATED ALWAYS ... STORED in Postgres, so they
are mapped read-only here.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Computed, FetchedValue, Date, DateTime, Float, ForeignKey, Integer, LargeBinary,
                        String, Text, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Hosted plans: false when its maker had already used their free trial (billing.claim_trial, migration 0052).
    trial: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    # Hosted plans only (HOSTED=true): the Polar subscription that pays for this workspace.
    billing_subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("billing_subscriptions.id", ondelete="SET NULL"))
    # When the payer chose this workspace to be one its plan covers (migration 0023); chosen ones come first.
    billing_chosen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Sign-in rules an owner sets (migration 0036, app/workspace_rules.py): members need two-factor sign-in to
    # open the workspace; only these email domains (space-separated, lower case) may join. NULL means any.
    require_two_factor: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    email_domains: Mapped[str | None] = mapped_column(Text)
    # Links that share a report outside the workspace (migration 0042, app/report_shares.py): an owner's switch, off
    # by default.
    report_sharing: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    # AI tag suggestions on every new interview (migration 0046, app/ai/tag_suggest.py): an owner's switch, off by
    # default, because each new interview then goes to the workspace's AI provider without anyone pressing a button.
    ai_tag_suggestions: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    # Search by meaning (migration 0047, app/meaning.py): 'built_in' | 'own_key' | 'off', and for 'own_key' the
    # embeddings model on the workspace's own AI server. The vectors live in meaning_items / meaning_vectors, which
    # exist only where Postgres has pgvector, so they have no ORM classes: app/meaning.py uses plain SQL.
    meaning_search: Mapped[str] = mapped_column(Text, server_default="built_in", default="built_in")
    meaning_model: Mapped[str | None] = mapped_column(Text)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    # Private projects (migration 0017): only the workspace's owners and the project's members see them.
    private: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ProjectMember(Base):
    """Who may see a private project besides the workspace's owners (migration 0017). They must also still
    be members of the workspace; their workspace role decides what they may do there."""
    __tablename__ = "project_members"
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectRole(Base):
    """A member's role on one project, in place of their workspace role there (migration 0060, step 74).
    auth.project_role applies it: one that lowers always, one that raises only while the plan has the feature."""
    __tablename__ = "project_roles"
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(Text)  # viewer | editor
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomRole(Base):
    """A workspace's named role (migration 0060, step 74): read everything, change what ``permissions`` lists
    (keys of auth.PERMISSIONS). Given to viewers through workspace_members.custom_role_id."""
    __tablename__ = "custom_roles"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    permissions: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailLink(Base):
    """A one-time link sent by email (migration 0018): a password reset or the sign-up address check.
    Only the token's hash is kept; ``email`` is the address it went to, so a link stops working if the
    account's address changes."""
    __tablename__ = "email_links"
    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(Text)  # reset | confirm
    email: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BillingNotice(Base):
    """A billing email already sent to a workspace's owners (app/billing/notices.py), so each goes once."""
    __tablename__ = "billing_notices"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)        # trial_ending | payment_failed | plan_ended | plan_limits | hours_80 | hours_used_up
    period_key: Mapped[str] = mapped_column(Text, primary_key=True)  # which trial or billing period
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transcript(Base):
    __tablename__ = "transcripts"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300))
    participant: Mapped[str | None] = mapped_column(String(200))
    interview_date: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(40), server_default="paste")
    source_ref: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    segments: Mapped[list | None] = mapped_column(JSONB)
    # Link to the team's own copy of the recording (migration 0011); see app/recording.py.
    recording_url: Mapped[str | None] = mapped_column(Text)
    # Expression lives in the migration; Computed() keeps it out of INSERT/UPDATE.
    search: Mapped[str | None] = mapped_column(TSVECTOR, Computed("see migration", persisted=True), deferred=True)
    # md5 of the text with spaces and case evened out, made by Postgres (migration 0047): finds an interview twice
    body_hash: Mapped[str | None] = mapped_column(Text, Computed("see migration", persisted=True), deferred=True)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("import_batches.id", ondelete="SET NULL"))
    # Set by a retention rule (app/retention.py, migration 0054): read-only, left out of default lists
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    highlights: Mapped[list["Highlight"]] = relationship(back_populates="transcript", passive_deletes=True)


class Highlight(Base):
    __tablename__ = "highlights"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    # Nullable: imported highlights (e.g. from a Dovetail CSV) may not map to a transcript position.
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    start_offset: Mapped[int | None] = mapped_column(Integer)
    end_offset: Mapped[int | None] = mapped_column(Integer)
    start_ms: Mapped[int | None] = mapped_column(Integer)
    end_ms: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(40), server_default="manual")
    source_ref: Mapped[str | None] = mapped_column(Text)
    search: Mapped[str | None] = mapped_column(TSVECTOR, Computed("see migration", persisted=True), deferred=True)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("import_batches.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    transcript: Mapped[Transcript | None] = relationship(back_populates="highlights")

    @property
    def recording_link(self) -> str | None:
        """Address that plays this quote in the team's own recording (at its time where the host allows)."""
        from app.recording import play_link
        link = play_link(self.transcript.recording_url if self.transcript else None, self.start_ms)
        return link.href if link else None
    tags: Mapped[list["Tag"]] = relationship(secondary="highlight_tags", lazy="selectin")


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # NULL project_id = workspace-wide tag; set = project tag (mirrors Dovetail's tag scopes).
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    color: Mapped[str | None] = mapped_column(String(7))
    description: Mapped[str | None] = mapped_column(Text)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("import_batches.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HighlightTag(Base):
    __tablename__ = "highlight_tags"
    highlight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("highlights.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SavedSearch(Base):
    """One person's named search in a workspace (app/search_web.py, migration 0028)."""
    __tablename__ = "saved_searches"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    params: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class WorkspaceOnboarding(Base):
    """How far a workspace has got through the first-run steps (migration 0025): the time each was first
    reached. Filled in by database triggers on insert; app/onboarding.py reads it. Times only, no content."""
    __tablename__ = "workspace_onboarding"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    first_project_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_transcript_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_highlight_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_question_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sample_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Migration 0048 (conversion funnel): the first interview the team added itself (not the sample project's), and
    # when a payment for its plan first went through.
    first_own_transcript_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceAISettings(Base):
    __tablename__ = "workspace_ai_settings"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(Text, server_default="anthropic")
    model: Mapped[str | None] = mapped_column(Text)
    base_url: Mapped[str | None] = mapped_column(Text)  # providers 'openai' and 'azure' (migration 0010)
    api_version: Mapped[str | None] = mapped_column(Text)  # 'azure' only; NULL = Azure's v1 API
    # Fernet token made with SECRET_KEY; never the plain key. See app/ai/keys.py.
    api_key_encrypted: Mapped[str | None] = mapped_column(Text)
    key_hint: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AIResult(Base):
    __tablename__ = "ai_results"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # themes | summary | answer
    question: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    asked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # 0044
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CrossAnswer(Base):
    """An AI answer drawn from several projects of a workspace (app/ai/cross.py, migration 0030). Shown only to
    people who can see every project in ``project_ids``; deleting one of those projects deletes the answer."""
    __tablename__ = "cross_answers"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    asked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    question: Mapped[str] = mapped_column(Text)
    project_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    result: Mapped[dict] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvidenceCheck(Base):
    """A claim (or a decision note) weighed against the research by the AI, with cited evidence for and against and
    flagged contradictions (app/ai/evidence.py, migration 0032). Shown only to people who can see every project in
    ``project_ids``; deleting one of those projects deletes the check; deleting its decision note keeps it."""
    __tablename__ = "evidence_checks"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    asked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decision_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("decisions.id", ondelete="SET NULL"))
    claim: Mapped[str] = mapped_column(Text)
    project_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    result: Mapped[dict] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- accounts (migration 0004) ------------------------------------------------------

class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # NULL: signed up openly and hasn't used the link in the confirmation email yet (app/mail.py). An account that was
    # never asked keeps the default, so this alone doesn't say the address was checked: see email_proven.
    email_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())
    terms_version: Mapped[str | None] = mapped_column(Text)  # the TERMS_VERSION this account agreed to
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # billing.claim_trial
    # Two-factor sign-in (app/two_factor.py). totp_secret is encrypted; totp_enabled_at NULL means off.
    totp_secret: Mapped[str | None] = mapped_column(Text)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    # Service account (migration 0056, app/service_accounts.py): a non-person member of this one workspace.
    service_workspace_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))

    @property
    def display_name(self) -> str:
        return self.name or self.email

    @property
    def is_service(self) -> bool:
        return self.service_workspace_id is not None

    @property
    def email_proven(self) -> bool:
        """Something reached or checked this address: a link we mailed, or a sign-in provider (the only way to make an
        account with no password). The column default is the moment the row was made, so a date equal to created_at
        means nobody asked, and whoever typed the address may not own it."""
        return self.email_confirmed_at is not None and (self.password_hash is None
                                                        or self.email_confirmed_at != self.created_at)


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(Text)  # owner | editor | viewer
    # Hosted plans (migration 0023): the owner or editor role this viewer gets back when the plan has room.
    paused_role: Mapped[str | None] = mapped_column(Text)
    # Step 74 (migration 0060): a viewer's custom role (Business); a trigger clears it when the role isn't viewer.
    custom_role_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), server_default=FetchedValue(),
                                                             server_onupdate=FetchedValue())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(lazy="joined")


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(Text)


class RecoveryCode(Base):
    __tablename__ = "user_recovery_codes"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    code_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginChallenge(Base):
    """A log-in whose password was right and that now waits for a two-factor code."""
    __tablename__ = "login_challenges"
    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    next: Mapped[str | None] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")


class UserIdentity(Base):
    """A Google, Apple or GitHub account linked to a Vaundro account (app/social_login.py, migration 0061)."""
    __tablename__ = "user_identities"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)  # the provider's own stable id for the person
    email: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    prefix: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text, server_default="read")  # read | write
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceInvite(Base):
    __tablename__ = "workspace_invites"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    email: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class AuditEvent(Base):
    """Append-only (enforced by triggers in migration 0005). Write with app.audit.record."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_email: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    ip: Mapped[str | None] = mapped_column(Text)


class TranscriptView(Base):
    """Append-only, like AuditEvent (migration 0006). Write with app.access_log.record_view."""
    __tablename__ = "transcript_views"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    transcript_title: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_email: Mapped[str | None] = mapped_column(Text)
    via: Mapped[str] = mapped_column(Text)  # web | API | API token | MCP | export
    ip: Mapped[str | None] = mapped_column(Text)


class RailwayAuditEvent(Base):
    """A copy of one Railway audit log entry (migration 0007). Append-only, kept at least a year.
    Written by app.railway_audit."""
    __tablename__ = "railway_audit_events"
    id: Mapped[str] = mapped_column(Text, primary_key=True)  # Railway's id
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    copied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    event_type: Mapped[str] = mapped_column(Text)
    workspace_id: Mapped[str | None] = mapped_column(Text)
    project_id: Mapped[str | None] = mapped_column(Text)
    environment_id: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    context: Mapped[dict] = mapped_column(JSONB, default=dict)


class RailwayAuditRun(Base):
    __tablename__ = "railway_audit_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok: Mapped[bool] = mapped_column(default=False)
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    added: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class BackupRun(Base):
    """One nightly copy of the database to off-site storage (app/backups.py, migration 0020)."""
    __tablename__ = "backup_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok: Mapped[bool] = mapped_column(default=False)
    key: Mapped[str | None] = mapped_column(Text)
    bytes: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(Text)


class RestoreDrill(Base):
    """A restore drill the operator did on their own computer and recorded (migration 0028, app/ops.py)."""
    __tablename__ = "restore_drills"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    done_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    copy_key: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[str | None] = mapped_column(Text)


class BillingSubscription(Base):
    """A Polar subscription as Polar's webhooks last described it (migration 0008)."""
    __tablename__ = "billing_subscriptions"
    id: Mapped[uuid.UUID] = _pk()
    polar_subscription_id: Mapped[str] = mapped_column(Text, unique=True)
    polar_customer_id: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    plan: Mapped[str] = mapped_column(Text)  # starter | team | business
    billing_interval: Mapped[str] = mapped_column(Text, server_default="month")  # month | year (migration 0012)
    founding: Mapped[bool] = mapped_column(Boolean, server_default="false")  # used the launch offer (0012)
    status: Mapped[str] = mapped_column(Text)  # Polar's status: active, trialing, past_due, canceled, unpaid, ...
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # migration 0015
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, server_default="false")
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    polar_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What Polar charges each period now, in cents after any discount (migration 0039); None until a webhook says.
    amount: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class OrgAdmin(Base):
    """Someone the payer of a Business subscription lets manage members across its workspaces (migration 0051)."""
    __tablename__ = "org_admins"
    billing_subscription_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("billing_subscriptions.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(lazy="joined", foreign_keys=[user_id])


class OrgTemplate(Base):
    """A Business organization's set-up to reuse across its workspaces (migration 0057, app/org_templates.py)."""
    __tablename__ = "org_templates"
    id: Mapped[uuid.UUID] = _pk()
    billing_subscription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing_subscriptions.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="", default="")
    tags: Mapped[list] = mapped_column(JSONB, server_default="[]", default=list)  # {name, color, description}
    questions: Mapped[list] = mapped_column(JSONB, server_default="[]", default=list)  # question texts
    report_templates: Mapped[list] = mapped_column(JSONB, server_default="[]", default=list)  # {name, description, sections, findings}
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BillingWebhookEvent(Base):
    __tablename__ = "billing_webhook_events"
    id: Mapped[str] = mapped_column(Text, primary_key=True)  # Polar's webhook-id header
    event_type: Mapped[str] = mapped_column(Text)
    polar_subscription_id: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BillingOrder(Base):
    """A Polar order (one payment) as Polar's webhooks last described it (migration 0037). Amounts in cents."""
    __tablename__ = "billing_orders"
    id: Mapped[uuid.UUID] = _pk()
    polar_order_id: Mapped[str] = mapped_column(Text, unique=True)
    polar_subscription_id: Mapped[str | None] = mapped_column(Text)
    billing_subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("billing_subscriptions.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text)  # pending | paid | refunded | partially_refunded
    billing_reason: Mapped[str | None] = mapped_column(Text)  # purchase | subscription_create | _cycle | _update
    total_amount: Mapped[int] = mapped_column(Integer, server_default="0")
    refunded_amount: Mapped[int] = mapped_column(Integer, server_default="0")
    currency: Mapped[str] = mapped_column(Text, server_default="usd")
    invoice_number: Mapped[str | None] = mapped_column(Text)
    invoice_ready: Mapped[bool] = mapped_column(Boolean, server_default="false")
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    polar_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TranscriptionUsage(Base):
    """Seconds of audio one finished transcription used, for hosted plans' hours (migration 0015)."""
    __tablename__ = "transcription_usage"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"))
    billing_subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("billing_subscriptions.id", ondelete="SET NULL"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    seconds: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TranscriptionJob(Base):
    """An uploaded recording waiting to be, or being, transcribed (migration 0009, app/transcription)."""
    __tablename__ = "transcription_jobs"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(Text)
    participant: Mapped[str | None] = mapped_column(Text)
    interview_date: Mapped[date | None] = mapped_column(Date)
    filename: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger, server_default="0")
    model: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    num_speakers: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, server_default="uploading")  # uploading|queued|running|held|done|failed
    stage: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    duration_s: Mapped[float | None] = mapped_column(Float)
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transcripts.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    server_fault: Mapped[bool] = mapped_column(Boolean, server_default="false")  # failed because of the server
    retried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last put back after a crash


# --- research reports (migration 0024, app/reports.py) ------------------------------

class Report(Base):
    __tablename__ = "reports"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, server_default="", default="")
    objectives: Mapped[str] = mapped_column(Text, server_default="", default="")
    limitations: Mapped[str] = mapped_column(Text, server_default="", default="")
    recommendations: Mapped[str] = mapped_column(Text, server_default="", default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    # Marked published by an editor (migration 0041): the report.published webhook event. Set with plain SQL so it
    # isn't a version of the report's text (app/versions.py).
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who last changed each section and when (migration 0042): {"summary": {"by": user id, "at": ISO time}}.
    edited: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # A reviewer's approval of the report as it is now (migration 0058, app/report_review.py). Set and cleared with
    # plain SQL, so approving isn't a version of the text; any change to the text clears it.
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_hash: Mapped[str | None] = mapped_column(Text)


class ReportFinding(Base):
    __tablename__ = "report_findings"
    id: Mapped[uuid.UUID] = _pk()
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, server_default="", default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportQuote(Base):
    """A highlight used in a report. Its words, interview and participant are copied in when it is added, so the
    report still reads right if the highlight is deleted later (``highlight_id`` is then NULL)."""
    __tablename__ = "report_quotes"
    id: Mapped[uuid.UUID] = _pk()
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    finding_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("report_findings.id", ondelete="CASCADE"))
    highlight_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("highlights.id", ondelete="SET NULL"))
    stance: Mapped[str] = mapped_column(Text, server_default="supports", default="supports")  # supports | contradicts
    position: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    transcript_title: Mapped[str | None] = mapped_column(Text)
    participant: Mapped[str | None] = mapped_column(Text)
    interview_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- decision notes (migration 0028, app/decisions.py) -------------------------------

class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text)
    question: Mapped[str] = mapped_column(Text, server_default="", default="")
    outcome: Mapped[str] = mapped_column(Text, server_default="", default="")
    rationale: Mapped[str] = mapped_column(Text, server_default="", default="")
    status: Mapped[str] = mapped_column(Text, server_default="proposed", default="proposed")
    decided_on: Mapped[date | None] = mapped_column(Date)
    decided_by: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    evidence_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DecisionEvidence(Base):
    """A highlight behind a decision. Copied in when added, like a report quote (``highlight_id`` NULL once deleted)."""
    __tablename__ = "decision_evidence"
    id: Mapped[uuid.UUID] = _pk()
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"))
    highlight_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("highlights.id", ondelete="SET NULL"))
    stance: Mapped[str] = mapped_column(Text, server_default="supports", default="supports")  # supports | contradicts
    position: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    transcript_title: Mapped[str | None] = mapped_column(Text)
    participant: Mapped[str | None] = mapped_column(Text)
    interview_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DecisionLink(Base):
    """A report, or one finding of a report, that a decision rests on. Titles are copied in when linked."""
    __tablename__ = "decision_links"
    id: Mapped[uuid.UUID] = _pk()
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"))
    report_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reports.id", ondelete="SET NULL"))
    finding_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("report_findings.id", ondelete="SET NULL"))
    report_title: Mapped[str] = mapped_column(Text)
    finding_title: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DecisionEvent(Base):
    """One line of a decision's history: created, a status change or an owner change."""
    __tablename__ = "decision_events"
    id: Mapped[uuid.UUID] = _pk()
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # created | status | owner
    status: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- comments, @mentions and the notification inbox (migration 0029, app/comments.py) ----------------

class Comment(Base):
    """A comment on exactly one highlight, interview, report or decision note. ``parent_id`` makes it a reply."""
    __tablename__ = "comments"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    highlight_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("highlights.id", ondelete="CASCADE"))
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    report_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    decision_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("comments.id", ondelete="CASCADE"))
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Shown when author_id is NULL: the writer's name from a workspace export brought in from another server
    # (migration 0033, app/workspace_import.py).
    author_name: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A client's comment from a portal (migration 0059, app/portals.py); author_name holds their name.
    portal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("portals.id", ondelete="SET NULL"))


class CommentMention(Base):
    __tablename__ = "comment_mentions"
    comment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("comments.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class Notification(Base):
    """One line of a person's inbox: a mention, a reply, or being made a decision's owner."""
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))  # None: security
    kind: Mapped[str] = mapped_column(Text)  # mention | reply | assigned | urgent | published | review | security | client
    comment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("comments.id", ondelete="CASCADE"))
    decision_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"))
    # Automations (migration 0050, app/automations.py): kind urgent -> highlight_id, published -> report_id,
    # review -> tag_id with the interviews to review in transcript_ids.
    highlight_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("highlights.id", ondelete="CASCADE"))
    report_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    tag_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"))
    transcript_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # app/notify_email.py
    # Security alerts (migration 0053, app/security_alerts.py): kind security, for the workspace's owners.
    alert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("security_alerts.id", ondelete="CASCADE"))


# --- recycle bin and version history (migration 0034, app/recycle_bin.py, app/versions.py) ---------------

class BinItem(Base):
    """Something deleted from a workspace, kept until ``purge_after`` so it can be brought back."""
    __tablename__ = "bin_items"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # no FK: may be in the bin too
    kind: Mapped[str] = mapped_column(Text)  # project | transcript | highlight | tag | report | decision
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    private_project: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    project_people: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}",
                                                            default=list)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReportVersion(Base):
    __tablename__ = "report_versions"
    id: Mapped[uuid.UUID] = _pk()
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    saved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DecisionVersion(Base):
    __tablename__ = "decision_versions"
    id: Mapped[uuid.UUID] = _pk()
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    saved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TranscriptVersion(Base):
    __tablename__ = "transcript_versions"
    id: Mapped[uuid.UUID] = _pk()
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    saved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TagVersion(Base):
    __tablename__ = "tag_versions"
    id: Mapped[uuid.UUID] = _pk()
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    saved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExportSchedule(Base):
    """A workspace's scheduled exports (app/scheduled_exports.py, migration 0043)."""
    __tablename__ = "export_schedules"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    every: Mapped[str] = mapped_column(Text)  # week | month
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ScheduledExport(Base):
    """One zip a schedule made, kept for the workspace's owners to download."""
    __tablename__ = "scheduled_exports"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(Text)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    transcripts: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    transcript_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}", default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExportEmail(Base):
    """An owner who wants an email (a link, never content) when a scheduled export is ready."""
    __tablename__ = "export_emails"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationPrefs(Base):
    """Which emails one person wants (app/notify_email.py). Made the first time it is needed; all on by default."""
    __tablename__ = "notification_prefs"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email_mention: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    email_reply: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    email_assigned: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    email_digest: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    email_automation: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)  # 0050
    email_key: Mapped[str] = mapped_column(Text)  # signs this person's "stop these emails" links
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DigestOptout(Base):
    """A person who stopped one workspace's digest."""
    __tablename__ = "digest_optouts"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspaceEmailSettings(Base):
    """What a workspace's owners chose about email: the digest, and whether emails may show quotes."""
    __tablename__ = "workspace_email_settings"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    digest_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    digest_audience: Mapped[str] = mapped_column(Text, server_default="everyone", default="everyone")
    digest_every_days: Mapped[int] = mapped_column(Integer, server_default="7", default=7)
    digest_weekday: Mapped[int] = mapped_column(Integer, server_default="0", default=0)  # 0 = Monday
    email_quotes: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    last_sent_on: Mapped[date | None] = mapped_column(Date)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class DigestSend(Base):
    __tablename__ = "digest_sends"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    period_key: Mapped[str] = mapped_column(Text, primary_key=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportTicket(Base):
    """A support request (migration 0040, app/support.py). Only what the customer and the operator write."""
    __tablename__ = "support_tickets"
    __mapper_args__ = {"eager_defaults": True}  # the number is known right after flush
    id: Mapped[uuid.UUID] = _pk()
    number: Mapped[int] = mapped_column(BigInteger, server_default=FetchedValue())  # bigserial: #12 on screen
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"))
    category: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="open", default="open")
    priority: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    reply_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_customer_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_operator_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportMessage(Base):
    __tablename__ = "support_messages"
    id: Mapped[uuid.UUID] = _pk()
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"))
    author: Mapped[str] = mapped_column(Text)  # customer | operator
    author_email: Mapped[str | None] = mapped_column(Text)  # the operator who wrote it
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportTemplate(Base):
    __tablename__ = "support_templates"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WebhookEndpoint(Base):
    """An address an owner wants events sent to (migration 0041, app/webhooks.py). The secret is encrypted."""
    __tablename__ = "webhook_endpoints"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    events: Mapped[list[str]] = mapped_column(ARRAY(Text))
    secret_enc: Mapped[str] = mapped_column(Text)
    include_quotes: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    include_private: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    disabled_reason: Mapped[str | None] = mapped_column(Text)
    failed_in_a_row: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    kind: Mapped[str] = mapped_column(Text, server_default="webhook", default="webhook")  # webhook | slack (0055)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class IntegrationSetting(Base):
    """A workspace's settings for one outside service (app/integrations/, migration 0055). Secret encrypted."""
    __tablename__ = "integration_settings"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    service: Mapped[str] = mapped_column(Text, primary_key=True)
    secret_enc: Mapped[str] = mapped_column(Text)
    key_hint: Mapped[str | None] = mapped_column(Text)
    settings: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict)
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ReportSchedule(Base):
    """A report emailed as a link weekly or monthly (app/integrations/report_schedule.py, migration 0055)."""
    __tablename__ = "report_schedules"
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    every: Mapped[str] = mapped_column(Text)  # week | month
    audience: Mapped[str] = mapped_column(Text, server_default="everyone", default="everyone")  # everyone | owners
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    stopped_by: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}", default=list)
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class WebhookDelivery(Base):
    """One event for one endpoint: the outbox and, for 30 days, the delivery log (migration 0041)."""
    __tablename__ = "webhook_deliveries"
    id: Mapped[uuid.UUID] = _pk()
    endpoint_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default="pending", default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    is_test: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TagRule(Base):
    """Words or phrases that tag a highlight without AI (migration 0041, app/tag_rules.py)."""
    __tablename__ = "tag_rules"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"))
    phrases: Mapped[list[str]] = mapped_column(ARRAY(Text))
    new_interviews: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    tagged_count: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
class ReportTemplate(Base):
    """A workspace's own report template (migration 0042). ``project_id`` set: seen only in that project."""
    __tablename__ = "report_templates"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="", default="")
    sections: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict)
    findings: Mapped[list] = mapped_column(JSONB, server_default="[]", default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReportShare(Base):
    """A link to one report for people outside the workspace (migration 0042, app/report_shares.py)."""
    __tablename__ = "report_shares"
    id: Mapped[uuid.UUID] = _pk()
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    label: Mapped[str] = mapped_column(Text, server_default="", default="")
    password_hash: Mapped[str | None] = mapped_column(Text)
    show_names: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    failed_tries: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    views: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportShareView(Base):
    """One view of a shared report (migration 0042). No foreign key to the link, so the log outlives it."""
    __tablename__ = "report_share_views"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    share_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    visitor: Mapped[str] = mapped_column(Text)
    viewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- client portals (migration 0059, app/portals.py) ------------------------------------------------------

class Portal(Base):
    """One client of an agency workspace, who reads the reports published to them."""
    __tablename__ = "portals"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PortalPerson(Base):
    """A client's person: not a user of the server; signs in to /portal with an emailed one-time link."""
    __tablename__ = "portal_people"
    id: Mapped[uuid.UUID] = _pk()
    portal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portals.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, server_default="", default="")
    invited_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    login_hash: Mapped[str | None] = mapped_column(Text, unique=True)
    login_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PortalSession(Base):
    __tablename__ = "portal_sessions"
    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portal_people.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PortalItem(Base):
    """A report published to a portal."""
    __tablename__ = "portal_items"
    id: Mapped[uuid.UUID] = _pk()
    portal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portals.id", ondelete="CASCADE"))
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(Text)


class PortalView(Base):
    """One time a portal person opened an item. No foreign keys but the workspace, so the log outlives them."""
    __tablename__ = "portal_views"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    portal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    person_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    viewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Collection(Base):
    """A named set of highlights from any projects of a workspace (migration 0044, app/research_collections.py)."""
    __tablename__ = "collections"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CollectionItem(Base):
    __tablename__ = "collection_items"
    collection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True)
    highlight_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("highlights.id", ondelete="CASCADE"), primary_key=True)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AIInstructions(Base):
    """A workspace's own instructions added to every AI run there (migration 0044, app/ai/team.py)."""
    __tablename__ = "ai_instructions"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AIQuestionTemplate(Base):
    """A research question the team saved to ask again (migration 0044, app/ai/team.py)."""
    __tablename__ = "ai_question_templates"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    question: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RedactionRules(Base):
    """A workspace's redaction rules (migration 0045, app/redaction.py): terms, kinds ticked first, reminder."""
    __tablename__ = "redaction_rules"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    terms: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}", default=list)
    kinds: Mapped[list[str]] = mapped_column(ARRAY(Text), default=lambda: ["email", "phone", "address", "name", "payment"])
    remind: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TagSuggestionRun(Base):
    """One AI pass over one interview for tag suggestions (migration 0046, app/ai/tag_suggest.py)."""
    __tablename__ = "tag_suggestion_runs"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text, server_default="queued", default="queued")  # queued|running|done|failed
    # person | new_interview | automation (after transcription, app/automations.py)
    trigger: Mapped[str] = mapped_column(Text, server_default="person", default="person")
    asked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    made: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    dropped: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    error: Mapped[str | None] = mapped_column(Text)
    help: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    transcript: Mapped[Transcript] = relationship()


class TagSuggestion(Base):
    """A tag the AI proposes for a passage or a highlight; a person accepts or rejects it (migration 0046)."""
    __tablename__ = "tag_suggestions"
    id: Mapped[uuid.UUID] = _pk()
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tag_suggestion_runs.id", ondelete="SET NULL"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"))
    highlight_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("highlights.id", ondelete="CASCADE"))
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    start_ms: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="pending", default="pending")  # pending|accepted|rejected
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    tag: Mapped[Tag] = relationship(lazy="joined")


# --- imports (migration 0047, app/imports.py) ---------------------------------------------------------------

class ImportBatch(Base):
    """One upload of interviews or one Dovetail CSV import: its report, and what to undo."""
    __tablename__ = "import_batches"
    id: Mapped[uuid.UUID] = _pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # interviews | dovetail_csv
    label: Mapped[str] = mapped_column(Text, server_default="", default="")
    status: Mapped[str] = mapped_column(Text, server_default="done", default="done")  # preview|done|undone|cancelled
    report: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    undone_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportStagedFile(Base):
    """A file (or pasted text) of an import that waits for a decision; gone once imported or cancelled."""
    __tablename__ = "import_staged_files"
    id: Mapped[uuid.UUID] = _pk()
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("import_batches.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(Text)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    title: Mapped[str | None] = mapped_column(Text)
    participant: Mapped[str | None] = mapped_column(Text)
    interview_date: Mapped[date | None] = mapped_column(Date)
    pasted: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- predefined automations (migration 0050, app/automations.py) -------------------------------------------------

class AutomationSettings(Base):
    """A workspace owners' automation switches. No row: every automation is off."""
    __tablename__ = "automation_settings"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    summary_on_upload: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    suggest_after_transcription: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    urgent_on: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    urgent_tag_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tags.id", ondelete="SET NULL"))
    urgent_notify: Mapped[str] = mapped_column(Text, server_default="owners", default="owners")  # owners|everyone|person
    urgent_person: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    review_on: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    review_threshold: Mapped[int] = mapped_column(Integer, server_default="5", default=5)
    review_person: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    published_on: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    published_notify: Mapped[str] = mapped_column(Text, server_default="everyone", default="everyone")
    published_person: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class AutomationRun(Base):
    """AI work an automation queued (a summary of a new interview), run by a background thread."""
    __tablename__ = "automation_runs"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # summary
    status: Mapped[str] = mapped_column(Text, server_default="queued", default="queued")  # queued|running|done|failed|skipped
    result_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_results.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutomationThemeReview(Base):
    """A (project, tag) that already produced a "review these interviews" task."""
    __tablename__ = "automation_theme_reviews"
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    interviews: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- security alerts (migration 0053, app/security_alerts.py) --------------------------------------------------

class SecurityAlertSettings(Base):
    """The owners' switch and thresholds for security alerts. No row means the defaults."""
    __tablename__ = "security_alert_settings"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    turned_on: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True)
    view_limit: Mapped[int] = mapped_column(Integer, server_default="50", default=50)
    view_minutes: Mapped[int] = mapped_column(Integer, server_default="60", default=60)
    export_limit: Mapped[int] = mapped_column(Integer, server_default="3", default=3)
    export_hours: Mapped[int] = mapped_column(Integer, server_default="24", default=24)
    domains: Mapped[str | None] = mapped_column(Text)  # space-separated, lower case; NULL: the sign-in rule's
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SecurityAlert(Base):
    """Something unusual one person did, told to the workspace's owners (inbox and email)."""
    __tablename__ = "security_alerts"
    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # many_views | many_exports | new_token | new_device | two_factor_off | outside_domain
    person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    person_email: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrgAIPolicy(Base):
    """A Business subscription's AI policy for the workspaces it covers (migration 0053, app/org_ai.py)."""
    __tablename__ = "org_ai_policies"
    billing_subscription_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("billing_subscriptions.id", ondelete="CASCADE"), primary_key=True)
    providers: Mapped[list[str]] = mapped_column(ARRAY(Text))
    servers: Mapped[str] = mapped_column(Text, server_default="", default="")  # allowed AI server hosts, one per line
    instructions: Mapped[str] = mapped_column(Text, server_default="", default="")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RetentionRule(Base):
    """A workspace's retention rule (app/retention.py, migration 0054)."""
    __tablename__ = "retention_rules"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    months: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(Text)  # archive | delete
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RetentionNotice(Base):
    """An interview a delete rule will remove, and when the owners were told (migration 0054)."""
    __tablename__ = "retention_notices"
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    warned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- branded reports and approval (migration 0058, app/report_branding.py, app/report_review.py) ---------------

class ReportSettings(Base):
    """A workspace owners' report branding and approval switch. No row: no branding, no approval needed."""
    __tablename__ = "report_settings"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    logo: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    logo_type: Mapped[str | None] = mapped_column(Text)
    brand_color: Mapped[str | None] = mapped_column(Text)
    footer: Mapped[str] = mapped_column(Text, server_default="", default="")
    approval_on: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ReportReviewer(Base):
    __tablename__ = "report_reviewers"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)

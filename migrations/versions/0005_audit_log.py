"""Audit log: an append-only record of sign-ins and owner/admin actions.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-11
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per security-relevant event: sign-ins (and failed ones), role changes,
-- invites, API tokens, AI key changes and deletions. workspace_id and actor_id
-- have no foreign keys on purpose, so the record outlives a deleted workspace,
-- project or account; actor_email keeps who it was. details never holds secrets.
CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    workspace_id uuid,
    actor_id uuid,
    actor_email text,
    action text NOT NULL,
    target text,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    ip text
);
CREATE INDEX audit_events_workspace_idx ON audit_events (workspace_id, id DESC);
CREATE INDEX audit_events_actor_idx ON audit_events (actor_id, id DESC);

-- Append-only: rows can never be changed, and can only be deleted once they are
-- more than a year old (the minimum retention). TRUNCATE is refused too.
CREATE FUNCTION audit_events_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'audit_events is append-only';
    END IF;
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'audit_events cannot be truncated';
    END IF;
    IF OLD.created_at > now() - interval '1 year' THEN
        RAISE EXCEPTION 'audit events are kept for at least one year';
    END IF;
    RETURN OLD;
END
$$;
CREATE TRIGGER audit_events_no_change BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_guard();
CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION audit_events_guard();
"""

DOWNGRADE = """
DROP TABLE audit_events;
DROP FUNCTION audit_events_guard();
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

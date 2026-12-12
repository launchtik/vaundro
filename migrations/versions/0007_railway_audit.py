"""Copies of the hosting platform's (Railway's) audit log, kept for at least a year.

Railway records who opened the server or database (and deploys, variable and
setting changes), but keeps those records only 48 hours on its Trial and Hobby
plans and 30 days on Pro. app/railway_audit.py copies them here on a schedule.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-12
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per Railway audit log entry, keyed by Railway's own id so copying the
-- same entry twice is a no-op. created_at is Railway's time for the event;
-- copied_at is when we stored it. Same append-only guard as audit_events.
CREATE TABLE railway_audit_events (
    id text PRIMARY KEY,
    created_at timestamptz NOT NULL,
    copied_at timestamptz NOT NULL DEFAULT now(),
    event_type text NOT NULL,
    workspace_id text,
    project_id text,
    environment_id text,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    context jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX railway_audit_events_created_idx ON railway_audit_events (created_at DESC);

CREATE TRIGGER railway_audit_events_no_change BEFORE UPDATE OR DELETE ON railway_audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_guard();
CREATE TRIGGER railway_audit_events_no_truncate BEFORE TRUNCATE ON railway_audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION audit_events_guard();

-- One row per copy run, so the operator can see that copying keeps working.
-- Not a log of anyone's actions; prune-logs keeps 90 days of it.
CREATE TABLE railway_audit_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    ok boolean NOT NULL DEFAULT false,
    fetched integer NOT NULL DEFAULT 0,
    added integer NOT NULL DEFAULT 0,
    error text
);
"""

DOWNGRADE = """
DROP TABLE railway_audit_runs;
DROP TABLE railway_audit_events;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

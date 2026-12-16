"""Transcription hours per plan (hosted plans, app/billing/usage.py).

transcription_usage keeps one row per finished transcription: how many seconds of audio it was, which
workspace it was for, and which subscription paid for it then. A plan's hours this billing period are the
sum of its subscription's rows since the period started, so a Business plan's workspaces share them and
deleting a project or a transcript doesn't give hours back. The rows hold no title, file name or text.
billing_subscriptions.current_period_start comes from Polar's webhooks, so the hours reset when Polar
starts a new period.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-16
"""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE billing_subscriptions ADD COLUMN current_period_start timestamptz;
CREATE TABLE transcription_usage (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid REFERENCES workspaces(id) ON DELETE SET NULL,
    billing_subscription_id uuid REFERENCES billing_subscriptions(id) ON DELETE SET NULL,
    job_id uuid,
    seconds double precision NOT NULL CONSTRAINT transcription_usage_seconds_check CHECK (seconds >= 0),
    recorded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX transcription_usage_subscription_idx ON transcription_usage (billing_subscription_id, recorded_at);
CREATE INDEX transcription_usage_workspace_idx ON transcription_usage (workspace_id, recorded_at);
"""

DOWNGRADE = """
DROP TABLE transcription_usage;
ALTER TABLE billing_subscriptions DROP COLUMN current_period_start;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

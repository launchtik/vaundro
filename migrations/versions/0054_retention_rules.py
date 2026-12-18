"""Retention rules (master plan step 75).

``retention_rules``: one row per workspace that has a rule. Interviews older than ``months`` (by interview date,
or the date they were added when there is none) are archived or deleted by a daily background job. No row means
nothing is ever archived or deleted by age.

``transcripts.archived_at``: set when a rule archives an interview. Archived interviews are read-only and left out
of the project's interview list and search unless asked for.

``retention_notices``: interviews a delete rule will remove, and when the owners were told. An interview is
deleted only once its notice is at least a week old.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-18
"""
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE transcripts ADD COLUMN archived_at timestamptz;

CREATE TABLE retention_rules (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    months integer NOT NULL CHECK (months BETWEEN 1 AND 120),
    action text NOT NULL CHECK (action IN ('archive', 'delete')),
    set_by uuid REFERENCES users(id) ON DELETE SET NULL,
    last_run_at timestamptz,
    last_error text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE retention_notices (
    transcript_id uuid PRIMARY KEY REFERENCES transcripts(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    warned_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX retention_notices_workspace ON retention_notices (workspace_id);
"""

DOWNGRADE = """
DROP TABLE retention_notices;
DROP TABLE retention_rules;
ALTER TABLE transcripts DROP COLUMN archived_at;
"""


def upgrade():
    op.execute(UPGRADE)


def downgrade():
    op.execute(DOWNGRADE)

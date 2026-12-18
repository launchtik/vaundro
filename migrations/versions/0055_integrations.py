"""Integrations (master plan step 71): Slack, scheduled reports, Notion export.

``webhook_endpoints.kind``: 'slack' rows are Slack incoming webhooks. They reuse the webhook outbox, retries and
log; the Slack address is itself a secret, so it is kept encrypted in ``secret_enc`` and ``url`` holds a masked copy.

``integration_settings``: one row per workspace and service (``notion``: the integration token encrypted with
SECRET_KEY, the parent page id in ``settings``).

``report_schedules``: a report emailed (as a link) weekly or monthly to workspace members; ``stopped_by`` lists
the people who used the email's stop link.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-19
"""
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE webhook_endpoints ADD COLUMN kind text NOT NULL DEFAULT 'webhook' CHECK (kind IN ('webhook', 'slack'));

CREATE TABLE integration_settings (
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    service text NOT NULL CHECK (service IN ('notion')),
    secret_enc text NOT NULL,
    key_hint text,
    settings jsonb NOT NULL DEFAULT '{}',
    set_by uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, service)
);

CREATE TABLE report_schedules (
    report_id uuid PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    every text NOT NULL CHECK (every IN ('week', 'month')),
    audience text NOT NULL DEFAULT 'everyone' CHECK (audience IN ('everyone', 'owners')),
    next_run_at timestamptz NOT NULL,
    last_run_at timestamptz,
    last_error text,
    stopped_by uuid[] NOT NULL DEFAULT '{}',
    set_by uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX report_schedules_due_idx ON report_schedules (next_run_at);
"""

DOWNGRADE = """
DROP TABLE report_schedules;
DROP TABLE integration_settings;
DELETE FROM webhook_endpoints WHERE kind = 'slack';
ALTER TABLE webhook_endpoints DROP COLUMN kind;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

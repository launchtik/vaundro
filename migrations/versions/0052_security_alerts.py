"""Security alerts and AI governance (master plan step 79).

``security_alert_settings``: one row per workspace, the owners' switch and thresholds. No row means the defaults
(on, 50 interview views in 60 minutes, 3 exports in 24 hours, no expected email domains beyond the workspace's
own sign-in rule).

``security_alerts``: each alert raised, with the person it is about. Built only from ``audit_events`` and
``transcript_views``; no new tracking.

``notifications`` gains the kind ``security``: an inbox line for each owner, pointing at an alert instead of a
project, so ``project_id`` may now be empty for that kind.

``org_ai_policies``: a Business subscription's AI policy for the workspaces it covers (allowed providers and
server hosts, instructions added to every AI answer).

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-18
"""
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE security_alert_settings (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    turned_on boolean NOT NULL DEFAULT true,
    view_limit integer NOT NULL DEFAULT 50 CHECK (view_limit BETWEEN 5 AND 10000),
    view_minutes integer NOT NULL DEFAULT 60 CHECK (view_minutes BETWEEN 5 AND 1440),
    export_limit integer NOT NULL DEFAULT 3 CHECK (export_limit BETWEEN 1 AND 100),
    export_hours integer NOT NULL DEFAULT 24 CHECK (export_hours BETWEEN 1 AND 168),
    domains text,
    updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE security_alerts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('many_views', 'many_exports', 'new_token', 'new_device', 'two_factor_off',
                                       'outside_domain')),
    person_id uuid REFERENCES users(id) ON DELETE SET NULL,
    person_email text,
    details jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX security_alerts_lookup ON security_alerts (workspace_id, kind, person_id, created_at DESC);
CREATE INDEX transcript_views_actor_idx ON transcript_views (workspace_id, actor_id, created_at DESC);

ALTER TABLE notifications ADD COLUMN alert_id uuid REFERENCES security_alerts(id) ON DELETE CASCADE;
ALTER TABLE notifications ALTER COLUMN project_id DROP NOT NULL;
ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check
    CHECK (kind IN ('mention', 'reply', 'assigned', 'urgent', 'published', 'review', 'security'));
ALTER TABLE notifications DROP CONSTRAINT notifications_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_check CHECK (CASE kind
    WHEN 'security' THEN alert_id IS NOT NULL AND project_id IS NULL
                         AND num_nonnulls(comment_id, decision_id, highlight_id, report_id, tag_id) = 0
    WHEN 'urgent' THEN highlight_id IS NOT NULL AND tag_id IS NOT NULL
                       AND num_nonnulls(comment_id, decision_id, report_id) = 0
    WHEN 'published' THEN report_id IS NOT NULL AND num_nonnulls(comment_id, decision_id, highlight_id, tag_id) = 0
    WHEN 'review' THEN tag_id IS NOT NULL AND num_nonnulls(comment_id, decision_id, highlight_id, report_id) = 0
    ELSE num_nonnulls(comment_id, decision_id) = 1 AND num_nonnulls(highlight_id, report_id, tag_id) = 0 END
    AND (kind = 'security' OR (project_id IS NOT NULL AND alert_id IS NULL)));
CREATE INDEX notifications_alert ON notifications (alert_id) WHERE alert_id IS NOT NULL;
CREATE TABLE org_ai_policies (
    billing_subscription_id uuid PRIMARY KEY REFERENCES billing_subscriptions(id) ON DELETE CASCADE,
    providers text[] NOT NULL,
    servers text NOT NULL DEFAULT '',
    instructions text NOT NULL DEFAULT '',
    updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
"""

DOWNGRADE = """
DROP TABLE org_ai_policies;
DELETE FROM notifications WHERE kind = 'security';
ALTER TABLE notifications DROP CONSTRAINT notifications_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_check CHECK (CASE kind
    WHEN 'urgent' THEN highlight_id IS NOT NULL AND tag_id IS NOT NULL
                       AND num_nonnulls(comment_id, decision_id, report_id) = 0
    WHEN 'published' THEN report_id IS NOT NULL AND num_nonnulls(comment_id, decision_id, highlight_id, tag_id) = 0
    WHEN 'review' THEN tag_id IS NOT NULL AND num_nonnulls(comment_id, decision_id, highlight_id, report_id) = 0
    ELSE num_nonnulls(comment_id, decision_id) = 1 AND num_nonnulls(highlight_id, report_id, tag_id) = 0 END);
ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check
    CHECK (kind IN ('mention', 'reply', 'assigned', 'urgent', 'published', 'review'));
ALTER TABLE notifications ALTER COLUMN project_id SET NOT NULL;
ALTER TABLE notifications DROP COLUMN alert_id;
DROP INDEX transcript_views_actor_idx;
DROP TABLE security_alerts;
DROP TABLE security_alert_settings;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

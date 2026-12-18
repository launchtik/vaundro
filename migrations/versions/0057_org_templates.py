"""Organization templates for Business plans (master plan step 76).

``org_templates``: a set-up (workspace tags, research question templates and report templates) that the payer of a
Business subscription or one of its organization admins saved from one covered workspace, to add to the others or to
a new project. Applying copies rows into the workspace; nothing here links back to them.

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-18
"""
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE org_templates (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        billing_subscription_id uuid NOT NULL REFERENCES billing_subscriptions(id) ON DELETE CASCADE,
        name text NOT NULL,
        description text NOT NULL DEFAULT '',
        tags jsonb NOT NULL DEFAULT '[]',
        questions jsonb NOT NULL DEFAULT '[]',
        report_templates jsonb NOT NULL DEFAULT '[]',
        created_by uuid REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX org_templates_sub ON org_templates (billing_subscription_id);
    """)


def downgrade() -> None:
    op.execute("DROP TABLE org_templates")

"""Organization admins for Business plans (master plan step 72).

``org_admins``: people the payer of a Business subscription lets manage the members of every workspace the
plan covers, at /org. It grants no access to research: an organization admin sees a workspace's content only
as one of its members.

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-18
"""
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE org_admins (
        billing_subscription_id uuid NOT NULL REFERENCES billing_subscriptions(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        added_by uuid REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (billing_subscription_id, user_id)
    );
    CREATE INDEX org_admins_user ON org_admins (user_id);
    """)


def downgrade() -> None:
    op.execute("DROP TABLE org_admins")

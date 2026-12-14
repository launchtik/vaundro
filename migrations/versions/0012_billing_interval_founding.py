"""Yearly plans and founding customers on billing subscriptions.

billing_interval says whether a subscription is billed each month or each year (from its
Polar product). founding marks a subscription that used the launch offer: it keeps the
launch price for its first 12 months. It is never unset, so cancelled founding
subscriptions still count toward LAUNCH_OFFER_LIMIT.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-14
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE billing_subscriptions
    ADD COLUMN billing_interval text NOT NULL DEFAULT 'month'
        CONSTRAINT billing_subscriptions_interval_check CHECK (billing_interval IN ('month', 'year')),
    ADD COLUMN founding boolean NOT NULL DEFAULT false;
"""

DOWNGRADE = """
ALTER TABLE billing_subscriptions DROP COLUMN founding, DROP COLUMN billing_interval;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

"""Hosted plans: what Polar charges for a subscription now (master plan step 16, the sandbox billing test).

Polar's subscription carries ``amount`` (cents, after any discount) and ``currency``. The billing page worked
the price out from the plan and the founding-customer flag, which is wrong when a founding customer changes
plan or interval in Polar: Polar keeps the old plan's launch discount (a fixed amount), so a Starter founding
customer who moves to Team pays $79, not the $59 the page showed. The page now shows Polar's amount when it
differs from the worked-out price.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-18
"""
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE billing_subscriptions ADD COLUMN amount integer, ADD COLUMN currency text")


def downgrade() -> None:
    op.execute("ALTER TABLE billing_subscriptions DROP COLUMN amount, DROP COLUMN currency")

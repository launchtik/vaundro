"""Hosted plans: Polar orders (payments), so the payer can see their payments and get invoices in Vaundro
(master plan step 36, the account center).

One row per Polar order, kept in step by Polar's ``order.*`` webhooks. Only what the payments list needs:
amounts in cents, currency, status, why Polar made the order, the invoice number and whether Polar has made
the invoice. No names, addresses or card details: Polar keeps those, and the invoice itself is fetched from
Polar when the payer asks for it. Rows outlive the subscription row and the account (SET NULL), because a
payment record has to.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-18
"""
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE billing_orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    polar_order_id text NOT NULL UNIQUE,
    polar_subscription_id text,
    billing_subscription_id uuid REFERENCES billing_subscriptions(id) ON DELETE SET NULL,
    status text NOT NULL,
    billing_reason text,
    total_amount integer NOT NULL DEFAULT 0,
    refunded_amount integer NOT NULL DEFAULT 0,
    currency text NOT NULL DEFAULT 'usd',
    invoice_number text,
    invoice_ready boolean NOT NULL DEFAULT false,
    ordered_at timestamptz,
    polar_modified_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX billing_orders_subscription_idx ON billing_orders (billing_subscription_id, ordered_at DESC);
"""

DOWNGRADE = """
DROP TABLE billing_orders;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

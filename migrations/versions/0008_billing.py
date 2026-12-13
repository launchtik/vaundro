"""Hosted plans: Polar subscriptions and which workspaces they pay for.

Only used when HOSTED=true. Self-hosted installs get the tables but never write to them.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per Polar subscription, kept in step by Polar's webhooks. The row is the
-- latest state Polar told us; Polar itself is the record of payments.
-- user_id is the account that started the checkout (SET NULL so deleting the account
-- keeps the billing record). polar_modified_at lets us ignore events that arrive late.
CREATE TABLE billing_subscriptions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    polar_subscription_id text NOT NULL UNIQUE,
    polar_customer_id text,
    user_id uuid REFERENCES users(id) ON DELETE SET NULL,
    plan text NOT NULL CHECK (plan IN ('starter', 'team', 'business')),
    status text NOT NULL,
    current_period_end timestamptz,
    cancel_at_period_end boolean NOT NULL DEFAULT false,
    ended_at timestamptz,
    polar_modified_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX billing_subscriptions_user_idx ON billing_subscriptions (user_id);

-- The subscription that pays for a workspace. Starter and Team cover one workspace,
-- Business up to five. Deleting the subscription row never deletes a workspace.
ALTER TABLE workspaces ADD COLUMN billing_subscription_id uuid
    REFERENCES billing_subscriptions(id) ON DELETE SET NULL;
CREATE INDEX workspaces_billing_subscription_idx ON workspaces (billing_subscription_id);

-- Webhook deliveries already handled, by Polar's webhook-id, so a retried delivery is a no-op.
CREATE TABLE billing_webhook_events (
    id text PRIMARY KEY,
    event_type text NOT NULL,
    polar_subscription_id text,
    received_at timestamptz NOT NULL DEFAULT now()
);
"""

DOWNGRADE = """
DROP TABLE billing_webhook_events;
ALTER TABLE workspaces DROP COLUMN billing_subscription_id;
DROP TABLE billing_subscriptions;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

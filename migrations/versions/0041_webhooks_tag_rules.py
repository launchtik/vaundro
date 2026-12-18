"""Webhooks (master plan step 69) and tagging rules (step 70a); reports can be marked published.

``webhook_endpoints``: an HTTPS address an owner gave, the events it wants, and its signing secret (encrypted with
SECRET_KEY, shown to the owner once). ``webhook_deliveries``: one row per event per endpoint, the outbox the
sender thread works through, kept 30 days as the delivery log. Payloads carry ids and a few names, never interview
text; highlight quotes only where the owner ticked ``include_quotes``.

``tag_rules``: words or phrases that tag a highlight with no AI call ("too expensive" -> Pricing). A rule goes with
its tag (CASCADE), so the recycle bin brings it back with the tag.

``reports.published_at``: an editor marks a report published when it's ready; that is the ``report.published``
webhook event. It doesn't share the report outside the workspace.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-18
"""
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE webhook_endpoints (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    url text NOT NULL CHECK (url LIKE 'https://%' OR url LIKE 'http://%') CHECK (length(url) <= 500),
    description text CHECK (length(description) <= 200),
    events text[] NOT NULL CHECK (cardinality(events) >= 1),
    secret_enc text NOT NULL,
    include_quotes boolean NOT NULL DEFAULT false,
    include_private boolean NOT NULL DEFAULT false,
    enabled boolean NOT NULL DEFAULT true,
    disabled_reason text,
    failed_in_a_row integer NOT NULL DEFAULT 0,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX webhook_endpoints_workspace_idx ON webhook_endpoints (workspace_id);

CREATE TABLE webhook_deliveries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    endpoint_id uuid NOT NULL REFERENCES webhook_endpoints(id) ON DELETE CASCADE,
    event text NOT NULL,
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sending', 'sent', 'failed')),
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    claimed_at timestamptz,
    last_status integer,
    last_error text,
    is_test boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX webhook_deliveries_due_idx ON webhook_deliveries (next_attempt_at) WHERE status = 'pending';
CREATE INDEX webhook_deliveries_endpoint_idx ON webhook_deliveries (endpoint_id, created_at DESC);

CREATE TABLE tag_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    tag_id uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    phrases text[] NOT NULL CHECK (cardinality(phrases) BETWEEN 1 AND 30),
    new_interviews boolean NOT NULL DEFAULT false,
    enabled boolean NOT NULL DEFAULT true,
    tagged_count integer NOT NULL DEFAULT 0,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tag_rules_workspace_idx ON tag_rules (workspace_id);

ALTER TABLE reports ADD COLUMN published_at timestamptz;
"""

DOWNGRADE = """
ALTER TABLE reports DROP COLUMN published_at;
DROP TABLE tag_rules;
DROP TABLE webhook_deliveries;
DROP TABLE webhook_endpoints;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

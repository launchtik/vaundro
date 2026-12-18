"""Workspace redaction rules (master plan step 68, app/redaction.py).

``redaction_rules``: one row per workspace, set by its owners (Business plan): terms to redact in every interview,
which kinds of details are ticked when someone opens an interview's Redact page, and whether interviews that have
something to redact show a reminder. Redaction itself changes the interviews and their copies; it needs no table.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-18
"""
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE redaction_rules (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    terms text[] NOT NULL DEFAULT '{}' CHECK (cardinality(terms) <= 50),
    kinds text[] NOT NULL DEFAULT '{email,phone,address,name,payment}'
        CHECK (kinds <@ ARRAY['email', 'phone', 'address', 'name', 'payment']),
    remind boolean NOT NULL DEFAULT false,
    updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
"""

DOWNGRADE = """
DROP TABLE redaction_rules;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

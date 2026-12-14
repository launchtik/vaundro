"""Launch counts for the public demo (app/usage.py).

usage_counts holds one row per day and event name: how many times it happened, and how
many demo copies did it for the first time. Nothing else: no user, workspace, IP or text.
usage_seen remembers which demo copy already counted an event, so "first" counts once per
copy; its rows go with the workspace (ON DELETE CASCADE) when the demo copy is deleted.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-14
"""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE usage_counts (
    day date NOT NULL,
    event text NOT NULL CONSTRAINT usage_counts_event_check CHECK (event ~ '^[a-z_]{1,40}$'),
    total integer NOT NULL DEFAULT 0,
    firsts integer NOT NULL DEFAULT 0,
    PRIMARY KEY (day, event)
);
CREATE TABLE usage_seen (
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    event text NOT NULL,
    PRIMARY KEY (workspace_id, event)
);
"""

DOWNGRADE = """
DROP TABLE usage_seen;
DROP TABLE usage_counts;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

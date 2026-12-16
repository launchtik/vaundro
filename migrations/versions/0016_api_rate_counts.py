"""Requests per API token per minute, for hosted plans' API and MCP rate limits (app/billing/ratelimit.py).

One row per token and minute: how many requests it made. Rows older than a few minutes are deleted as new
minutes start. UNLOGGED: after a crash the counts start again from zero, which only lets one minute through.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-16
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE UNLOGGED TABLE api_rate_counts (
    token_id uuid NOT NULL,
    minute timestamptz NOT NULL,
    n integer NOT NULL,
    PRIMARY KEY (token_id, minute)
);
"""

DOWNGRADE = """
DROP TABLE api_rate_counts;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

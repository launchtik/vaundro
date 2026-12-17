"""Alerts by email (app/alerts.py): which problems were already sent, so they aren't sent twice.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-17
"""
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE alert_state (
            key text PRIMARY KEY,
            title text NOT NULL,
            since timestamptz NOT NULL,
            last_sent timestamptz NOT NULL
        )
    """)


def downgrade():
    op.execute("DROP TABLE alert_state")

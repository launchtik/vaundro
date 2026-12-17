"""Nightly off-site database copies (app/backups.py): one row per run.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-17
"""
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE backup_runs (
            id bigserial PRIMARY KEY,
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            ok boolean NOT NULL DEFAULT false,
            key text,
            bytes bigint,
            error text
        )
    """)


def downgrade():
    op.execute("DROP TABLE backup_runs")

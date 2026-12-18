"""Comments keep their writer's name when the writer has no account here (workspace re-import, app/workspace_import.py).

A workspace export moved to another Vaundro server brings comments whose writers may not have an account there yet.
`author_name` is shown in place of "Former member" when `author_id` is NULL, so who wrote what isn't lost.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-17
"""
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE comments ADD COLUMN author_name text CHECK (char_length(author_name) <= 320)")


def downgrade() -> None:
    op.execute("ALTER TABLE comments DROP COLUMN author_name")

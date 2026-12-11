"""Highlight source_ref for idempotent imports; index for matching transcripts by title.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE = """
-- Id (or content hash) of the highlight in the system it was imported from, so
-- re-importing the same Dovetail CSV does not create duplicates.
ALTER TABLE highlights ADD COLUMN source_ref text;
CREATE UNIQUE INDEX highlights_source_ref_uq ON highlights (project_id, source, source_ref)
    WHERE source_ref IS NOT NULL;
CREATE INDEX transcripts_project_title_idx ON transcripts (project_id, lower(title));
"""

DOWNGRADE = """
DROP INDEX transcripts_project_title_idx;
DROP INDEX highlights_source_ref_uq;
ALTER TABLE highlights DROP COLUMN source_ref;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

"""Index for a project's highlights, newest first.

The highlights page now lists 100 at a time, newest first (ORDER BY created_at DESC, id DESC with LIMIT/OFFSET).
With only the (project_id) index, every page read and sorted all of a project's highlights; this index serves
each page straight from its order. It starts with project_id, so it also does everything highlights_project_idx
did (the project's highlights, deleting a project), and replaces it.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-14
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE INDEX highlights_project_created_idx ON highlights (project_id, created_at DESC, id DESC);
DROP INDEX highlights_project_idx;
"""

DOWNGRADE = """
CREATE INDEX highlights_project_idx ON highlights (project_id);
DROP INDEX highlights_project_created_idx;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

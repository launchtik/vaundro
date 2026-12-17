"""Saved searches: a person's own named searches in a workspace (app/search_web.py).

Each row is one account's, in one workspace, and nobody else sees it. `params` holds the search page's query
(words, grouping, filters) as the page sends it; ids in it are checked again each time the search runs, so a
saved search can never reach a project or tag its owner can no longer see. `project_id` is set when the search was
saved from a project's search page, and the search goes when that project does.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-17
"""
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE saved_searches (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
            params jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE UNIQUE INDEX saved_searches_name ON saved_searches (user_id, workspace_id, lower(name))")


def downgrade() -> None:
    op.execute("DROP TABLE saved_searches")

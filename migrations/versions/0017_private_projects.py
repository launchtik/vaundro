"""Private projects (the hosted Team and Business plans' "private_projects" feature; see app/auth.py).

A private project is seen only by the workspace's owners and the people in project_members. A shared
project (the default) is seen by everyone in the workspace, as before.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-16
"""
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE projects ADD COLUMN private boolean NOT NULL DEFAULT false;
CREATE TABLE project_members (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, user_id)
);
CREATE INDEX project_members_user ON project_members (user_id);
"""

DOWNGRADE = """
DROP TABLE project_members;
ALTER TABLE projects DROP COLUMN private;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

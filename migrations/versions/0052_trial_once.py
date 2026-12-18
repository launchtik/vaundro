"""A free trial once per person, not once per workspace (hosted plans).

``users.trial_used_at``: when this person made the workspace that got their trial. Set for everyone who already owns
a workspace, from the oldest one they own.

``workspaces.trial``: false for a workspace made by someone whose trial was already used, which so starts without
one. Existing workspaces keep theirs.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-18
"""
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE users ADD COLUMN trial_used_at timestamptz;
ALTER TABLE workspaces ADD COLUMN trial boolean NOT NULL DEFAULT true;
UPDATE users u SET trial_used_at = o.first
  FROM (SELECT m.user_id, min(w.created_at) AS first FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id
         WHERE m.role = 'owner' GROUP BY m.user_id) o
 WHERE o.user_id = u.id;
"""

DOWNGRADE = """
ALTER TABLE workspaces DROP COLUMN trial;
ALTER TABLE users DROP COLUMN trial_used_at;
"""


def upgrade():
    op.execute(UPGRADE)


def downgrade():
    op.execute(DOWNGRADE)

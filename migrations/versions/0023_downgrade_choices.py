"""Choices an owner makes after a plan change (app/billing): which editors stay active, which workspace a plan covers.

- workspace_members.paused_role: someone who was an owner or editor and is a viewer for now, because the
  workspace's plan includes fewer editors and an owner chose who stays active. They get the role back when
  the plan has room again (a bigger plan, or a free place).
- workspaces.billing_chosen_at: when the person who pays chose this workspace to be one the plan covers.
  Chosen workspaces come first; otherwise the oldest ones are covered, as before.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-17
"""
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""ALTER TABLE workspace_members ADD COLUMN paused_role text
                  CHECK (paused_role IN ('owner', 'editor'))""")
    op.execute("ALTER TABLE workspaces ADD COLUMN billing_chosen_at timestamptz")


def downgrade():
    # Paused people go back to their role, so going back a version never quietly lowers anyone's access.
    op.execute("UPDATE workspace_members SET role = paused_role WHERE paused_role IS NOT NULL")
    op.execute("ALTER TABLE workspace_members DROP COLUMN paused_role")
    op.execute("ALTER TABLE workspaces DROP COLUMN billing_chosen_at")

"""Workspace sign-in rules set by an owner (app/workspace_rules.py).

- workspaces.require_two_factor: members must have two-factor sign-in on to open the workspace. A member
  without it keeps their membership, but every page, API and MCP request treats the workspace as closed to
  them until they turn it on.
- workspaces.email_domains: space-separated email domains (lower case) that may join; NULL means anyone the
  owners invite. Checked when someone joins; people already in the workspace stay.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-17
"""
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE workspaces ADD COLUMN require_two_factor boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE workspaces ADD COLUMN email_domains text")


def downgrade():
    op.execute("ALTER TABLE workspaces DROP COLUMN email_domains")
    op.execute("ALTER TABLE workspaces DROP COLUMN require_two_factor")

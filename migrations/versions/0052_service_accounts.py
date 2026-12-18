"""Service accounts (master plan step 80).

``users.service_workspace_id``: set for a service account, a non-person member of that one workspace that other
systems use through API tokens. It has no password (the CHECK below), so it can never sign in to the web app, and it
goes when its workspace is deleted. Its email is a made-up ``@service.invalid`` address that no email is sent to.

Audit streaming needs no new table: it is the ``audit.event`` webhook event (app/audit_stream.py).

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-18
"""
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE users ADD COLUMN service_workspace_id uuid REFERENCES workspaces(id) ON DELETE CASCADE;
ALTER TABLE users ADD CONSTRAINT users_service_no_password
    CHECK (service_workspace_id IS NULL OR password_hash IS NULL);
CREATE INDEX users_service_workspace_idx ON users (service_workspace_id) WHERE service_workspace_id IS NOT NULL;
"""

DOWNGRADE = """
DELETE FROM users WHERE service_workspace_id IS NOT NULL;
ALTER TABLE users DROP COLUMN service_workspace_id;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

"""Project roles and custom roles (master plan step 74).

``project_roles``: a member's role on one project (viewer or editor), set by an owner; it takes the place of their
workspace role there. ``custom_roles``: a workspace's named roles (Business), each a fixed list of permissions.
``workspace_members.custom_role_id``: a viewer who has a custom role. A trigger clears it whenever the member's
role becomes anything but viewer, so a custom role never rides along on a role it wasn't given with.

Revision ID: 0060
Revises: 0059
Create Date: 2026-12-19
"""
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE project_roles (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('viewer', 'editor')),
    set_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, user_id)
);
CREATE INDEX project_roles_user ON project_roles (user_id);

CREATE TABLE custom_roles (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
    permissions text[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id)
);
CREATE UNIQUE INDEX custom_roles_name ON custom_roles (workspace_id, lower(name));

ALTER TABLE workspace_members ADD COLUMN custom_role_id uuid,
    ADD CONSTRAINT workspace_members_custom_role FOREIGN KEY (workspace_id, custom_role_id)
        REFERENCES custom_roles (workspace_id, id) ON DELETE SET NULL (custom_role_id);

CREATE FUNCTION workspace_members_custom_role_viewer() RETURNS trigger AS $$
BEGIN
    IF NEW.role <> 'viewer' THEN
        NEW.custom_role_id := NULL;
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER workspace_members_custom_role_viewer BEFORE INSERT OR UPDATE ON workspace_members
    FOR EACH ROW EXECUTE FUNCTION workspace_members_custom_role_viewer();
"""

DOWNGRADE = """
DROP TRIGGER workspace_members_custom_role_viewer ON workspace_members;
DROP FUNCTION workspace_members_custom_role_viewer();
ALTER TABLE workspace_members DROP CONSTRAINT workspace_members_custom_role, DROP COLUMN custom_role_id;
DROP TABLE custom_roles;
DROP TABLE project_roles;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

"""Client research portals (master plan step 78).

``portals``: one client of an agency workspace. ``portal_people``: the client's people. They are not users of the
server and can't reach anything but /portal; they sign in with an emailed one-time link (``login_hash``).
``portal_sessions``: their browser sessions (sha256 of the cookie). ``portal_items``: reports published to a portal.
``portal_views``: every time a portal person opens an item (no foreign keys but the workspace, so the log outlives
what it names). ``comments.portal_id``: a comment a client wrote in the portal (``author_name`` holds their name), and inbox kind ``client`` for it.

Revision ID: 0059
Revises: 0058
Create Date: 2026-12-19
"""
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE portals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz,
    revoked_by uuid REFERENCES users(id) ON DELETE SET NULL
);
CREATE INDEX portals_workspace ON portals (workspace_id);

CREATE TABLE portal_people (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    portal_id uuid NOT NULL REFERENCES portals(id) ON DELETE CASCADE,
    email text NOT NULL,
    name text NOT NULL DEFAULT '',
    invited_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz,
    login_hash text UNIQUE,
    login_expires_at timestamptz,
    last_seen_at timestamptz
);
CREATE UNIQUE INDEX portal_people_live_email ON portal_people (portal_id, lower(email)) WHERE revoked_at IS NULL;

CREATE TABLE portal_sessions (
    token_hash text PRIMARY KEY,
    person_id uuid NOT NULL REFERENCES portal_people(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE TABLE portal_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    portal_id uuid NOT NULL REFERENCES portals(id) ON DELETE CASCADE,
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    published_by uuid REFERENCES users(id) ON DELETE SET NULL,
    published_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz,
    revoked_reason text
);
CREATE UNIQUE INDEX portal_items_live ON portal_items (portal_id, report_id) WHERE revoked_at IS NULL;

CREATE TABLE portal_views (
    id bigserial PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    portal_id uuid NOT NULL,
    item_id uuid NOT NULL,
    report_id uuid NOT NULL,
    person_id uuid NOT NULL,
    viewed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX portal_views_portal ON portal_views (portal_id, viewed_at DESC);

ALTER TABLE comments ADD COLUMN portal_id uuid REFERENCES portals(id) ON DELETE SET NULL;

-- inbox kind "client": a client's comment (comment_id set, like mention and reply)
ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check
    CHECK (kind IN ('mention', 'reply', 'assigned', 'urgent', 'published', 'review', 'security', 'client'));
"""

DOWNGRADE = """
DELETE FROM notifications WHERE kind = 'client';
ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check
    CHECK (kind IN ('mention', 'reply', 'assigned', 'urgent', 'published', 'review', 'security'));
ALTER TABLE comments DROP COLUMN portal_id;
DROP TABLE portal_views;
DROP TABLE portal_items;
DROP TABLE portal_sessions;
DROP TABLE portal_people;
DROP TABLE portals;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

"""Accounts: users, workspace membership with roles, login sessions, API tokens, invites.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-11
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

UPGRADE = """
-- People who can sign in. Emails are stored lower-cased. password_hash is an
-- argon2id hash (never the password). NULL password_hash = cannot log in with a
-- password (reserved for SSO later).
CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL UNIQUE CHECK (email = lower(email)),
    name text,
    password_hash text,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);

-- Who can use which workspace. owner: everything incl. members, billing and AI
-- key; editor: add and change research; viewer: read only. Hosted plans bill per
-- workspace, so membership (not the user) is what a plan counts.
CREATE TABLE workspace_members (
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX workspace_members_user_idx ON workspace_members (user_id);

-- Browser sessions. Only a SHA-256 of the cookie value is stored, so a database
-- leak does not hand out live sessions.
CREATE TABLE user_sessions (
    token_hash text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    user_agent text
);
CREATE INDEX user_sessions_user_idx ON user_sessions (user_id);

-- Personal API tokens for the JSON API and the MCP server (Bearer). scope read
-- = GET only; write = everything the user's roles allow.
CREATE TABLE api_tokens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name text NOT NULL,
    token_hash text NOT NULL UNIQUE,
    prefix text NOT NULL,
    scope text NOT NULL DEFAULT 'read' CHECK (scope IN ('read', 'write')),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz
);
CREATE INDEX api_tokens_user_idx ON api_tokens (user_id);

-- Invite links to a workspace. The link holds a random token; only its hash is
-- stored. email, when set, is the only address that may accept it.
CREATE TABLE workspace_invites (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    email text CHECK (email = lower(email)),
    role text NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
    token_hash text NOT NULL UNIQUE,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    accepted_at timestamptz,
    accepted_by uuid REFERENCES users(id) ON DELETE SET NULL
);
CREATE INDEX workspace_invites_ws_idx ON workspace_invites (workspace_id);
"""

DOWNGRADE = """
DROP TABLE workspace_invites;
DROP TABLE api_tokens;
DROP TABLE user_sessions;
DROP TABLE workspace_members;
DROP TABLE users;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

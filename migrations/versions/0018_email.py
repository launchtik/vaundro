"""Email (app/mail.py): one-time links for password resets and the sign-up address check, a record of
billing notices already sent, and when each account's address was confirmed.

Existing accounts count as confirmed: only new accounts from open sign-up are asked to confirm.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-16
"""
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

UPGRADE = """
-- New rows default to confirmed; open sign-up (app/web_auth.py) sets NULL until the link is used.
ALTER TABLE users ADD COLUMN email_confirmed_at timestamptz DEFAULT now();
UPDATE users SET email_confirmed_at = created_at;
CREATE TABLE email_links (
    token_hash text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose text NOT NULL CHECK (purpose IN ('reset', 'confirm')),
    email text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    used_at timestamptz
);
CREATE INDEX email_links_user ON email_links (user_id, purpose);
CREATE TABLE billing_notices (
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind text NOT NULL,
    period_key text NOT NULL,
    sent_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, kind, period_key)
);
"""

DOWNGRADE = """
DROP TABLE billing_notices;
DROP TABLE email_links;
ALTER TABLE users DROP COLUMN email_confirmed_at;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

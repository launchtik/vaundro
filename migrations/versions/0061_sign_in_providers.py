"""Sign-in with Google, Apple and GitHub (app/social_login.py).

``user_identities``: one row per provider account linked to a Vaundro account, found by the provider's own stable
id (``subject``), never by email. ``email`` is what the provider reported when the link was made, for the account page.

Revision ID: 0061
Revises: 0060
Create Date: 2026-12-19
"""
from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE user_identities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider text NOT NULL CHECK (provider IN ('google', 'apple', 'github')),
    subject text NOT NULL,
    email text,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    UNIQUE (provider, subject),
    UNIQUE (user_id, provider)
);
""")


def downgrade() -> None:
    op.execute("DROP TABLE user_identities")

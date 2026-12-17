"""Two-factor sign-in (app/two_factor.py): authenticator app secrets, recovery codes and the
half-finished log-ins that wait for a code.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-17
"""
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE users
            ADD COLUMN totp_secret text,            -- Fernet-encrypted with a key from SECRET_KEY
            ADD COLUMN totp_enabled_at timestamptz,  -- NULL: off (a secret without it is a setup in progress)
            ADD COLUMN totp_last_step bigint;        -- the last 30-second step used, so a code works once
        CREATE TABLE user_recovery_codes (
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            code_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            used_at timestamptz,
            PRIMARY KEY (user_id, code_hash)
        );
        CREATE TABLE login_challenges (
            token_hash text PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            next text,
            user_agent text,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            attempts integer NOT NULL DEFAULT 0
        );
        CREATE INDEX login_challenges_user ON login_challenges (user_id);
    """)


def downgrade():
    op.execute("""
        DROP TABLE login_challenges;
        DROP TABLE user_recovery_codes;
        ALTER TABLE users DROP COLUMN totp_secret, DROP COLUMN totp_enabled_at, DROP COLUMN totp_last_step;
    """)

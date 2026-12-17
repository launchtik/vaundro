"""Terms at sign-up (app/terms.py): which version of the terms each account agreed to, and when.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-17
"""
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE users ADD COLUMN terms_version text, ADD COLUMN terms_accepted_at timestamptz")


def downgrade():
    op.execute("ALTER TABLE users DROP COLUMN terms_version, DROP COLUMN terms_accepted_at")

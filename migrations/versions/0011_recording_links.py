"""Recording links: an optional link from an interview to the team's own copy of its recording.

Vaundro stores only the address, never the recording. Highlights use it to offer
"Play at 12:34". Only http and https addresses are accepted (checked in app/recording.py,
and again here so nothing else can get in).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-14
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE transcripts ADD COLUMN recording_url text
    CONSTRAINT transcripts_recording_url_check
    CHECK (recording_url IS NULL OR (recording_url ~* '^https?://[^/?#[:space:]]' AND length(recording_url) <= 2000));
"""

DOWNGRADE = """
ALTER TABLE transcripts DROP COLUMN recording_url;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

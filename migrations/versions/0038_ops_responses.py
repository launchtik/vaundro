"""Automatic ops responses (master plan step 31): which failed recordings were the server's fault, and email
counts by the hour.

``transcription_jobs.server_fault`` marks a recording that failed because of the server (it stopped twice, the
speech model was missing, or an unexpected error twice), not because of the file (no speech, unreadable).
Alerts count those. ``transcription_jobs.retried_at`` is when the worker last put a recording back in the queue
after it stopped or crashed.

``mail_counts`` holds, per hour, how many emails were sent, how many couldn't be sent, and how many Resend
reported as bounced or marked as spam. Counts only: never an address, a subject or a message.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-18
"""
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE transcription_jobs ADD COLUMN server_fault boolean NOT NULL DEFAULT false;
ALTER TABLE transcription_jobs ADD COLUMN retried_at timestamptz;
CREATE INDEX transcription_jobs_failed_idx ON transcription_jobs (finished_at) WHERE status = 'failed';

CREATE TABLE mail_counts (
    hour timestamptz PRIMARY KEY,
    sent integer NOT NULL DEFAULT 0,
    failed integer NOT NULL DEFAULT 0,
    bounced integer NOT NULL DEFAULT 0,
    complained integer NOT NULL DEFAULT 0
);
"""

DOWNGRADE = """
DROP TABLE mail_counts;
DROP INDEX transcription_jobs_failed_idx;
ALTER TABLE transcription_jobs DROP COLUMN retried_at;
ALTER TABLE transcription_jobs DROP COLUMN server_fault;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

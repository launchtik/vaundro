"""Recordings that wait for transcription hours (app/transcription/jobs.py, status "held").

A recording that doesn't fit in the hours left on a hosted plan, or arrives while the workspace is
read-only because of its plan, is kept and waits instead of failing (which deleted the recording).

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-17
"""
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE transcription_jobs DROP CONSTRAINT IF EXISTS transcription_jobs_status_check")
    op.execute("""ALTER TABLE transcription_jobs ADD CONSTRAINT transcription_jobs_status_check
                  CHECK (status IN ('uploading', 'queued', 'running', 'held', 'done', 'failed'))""")


def downgrade():
    # Held recordings can't be represented before this revision: put them back in the queue, where the
    # older worker fails them with the reason (as it did before).
    op.execute("UPDATE transcription_jobs SET status = 'queued' WHERE status = 'held'")
    op.execute("ALTER TABLE transcription_jobs DROP CONSTRAINT IF EXISTS transcription_jobs_status_check")
    op.execute("""ALTER TABLE transcription_jobs ADD CONSTRAINT transcription_jobs_status_check
                  CHECK (status IN ('uploading', 'queued', 'running', 'done', 'failed'))""")

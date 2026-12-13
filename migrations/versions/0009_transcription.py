"""Transcription of uploaded recordings: a job queue, and the recording itself while a job waits.

Only used when TRANSCRIBE is on (see docs/transcription.md). The recording is kept in the
database, in pieces, only until its job finishes or fails, so a separate worker container
needs nothing but the database to reach it.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-14
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per uploaded recording. A worker claims queued rows with FOR UPDATE SKIP LOCKED,
-- so several workers (or the app and a worker) never take the same job.
CREATE TABLE transcription_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    title text NOT NULL,
    participant text,
    interview_date date,
    filename text NOT NULL,
    size_bytes bigint NOT NULL DEFAULT 0,
    model text NOT NULL,
    language text,                       -- empty: detect
    num_speakers integer,                -- empty: detect
    status text NOT NULL DEFAULT 'uploading'
        CHECK (status IN ('uploading', 'queued', 'running', 'done', 'failed')),
    stage text,                          -- what the worker is doing, for the progress line
    progress real NOT NULL DEFAULT 0,    -- 0..1
    error text,                          -- shown to the person when status = failed
    attempts integer NOT NULL DEFAULT 0,
    duration_s real,
    transcript_id uuid REFERENCES transcripts(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    heartbeat_at timestamptz
);
CREATE INDEX transcription_jobs_project_idx ON transcription_jobs (project_id, created_at);
CREATE INDEX transcription_jobs_queue_idx ON transcription_jobs (created_at) WHERE status = 'queued';

-- The uploaded file, in pieces of a few MB. Deleted when the job is done or has failed.
CREATE TABLE transcription_audio (
    job_id uuid NOT NULL REFERENCES transcription_jobs(id) ON DELETE CASCADE,
    seq integer NOT NULL,
    data bytea NOT NULL,
    PRIMARY KEY (job_id, seq)
);

-- Workers say they are alive here, so the upload form can tell when nobody would pick a job up.
CREATE TABLE transcription_workers (
    id text PRIMARY KEY,
    models text[] NOT NULL DEFAULT '{}',
    seen_at timestamptz NOT NULL DEFAULT now()
);
"""

DOWNGRADE = """
DROP TABLE transcription_workers;
DROP TABLE transcription_audio;
DROP TABLE transcription_jobs;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

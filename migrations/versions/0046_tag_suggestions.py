"""AI tag suggestions (master plan step 63).

``tag_suggestion_runs``: one AI pass over one interview, made when a person presses "Suggest tags" or, when the
workspace's owners turned it on (``workspaces.ai_tag_suggestions``), queued for each new interview and run by a
background thread. Holds the state, the model and any error; never interview text.

``tag_suggestions``: one tag the AI proposes for one passage (or one existing highlight) of an interview. A person
accepts or rejects each one; nothing is tagged until then. Rejected ones are kept so the same tag on the same words
isn't suggested again.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-18
"""
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE workspaces ADD COLUMN ai_tag_suggestions boolean NOT NULL DEFAULT false;

CREATE TABLE tag_suggestion_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    trigger text NOT NULL DEFAULT 'person' CHECK (trigger IN ('person', 'new_interview')),
    asked_by uuid REFERENCES users(id) ON DELETE SET NULL,
    provider text,
    model text,
    made integer NOT NULL DEFAULT 0,
    dropped integer NOT NULL DEFAULT 0,
    error text CHECK (length(error) <= 1000),
    help text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX tag_suggestion_runs_transcript_idx ON tag_suggestion_runs (transcript_id, created_at DESC);
CREATE INDEX tag_suggestion_runs_due_idx ON tag_suggestion_runs (created_at) WHERE status IN ('queued', 'running');

CREATE TABLE tag_suggestions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid REFERENCES tag_suggestion_runs(id) ON DELETE SET NULL,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    tag_id uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    highlight_id uuid REFERENCES highlights(id) ON DELETE CASCADE,
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    quote text NOT NULL,
    start_ms integer,
    reason text CHECK (length(reason) <= 500),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected')),
    decided_by uuid REFERENCES users(id) ON DELETE SET NULL,
    decided_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (transcript_id, tag_id, start_offset, end_offset)
);
CREATE INDEX tag_suggestions_pending_idx ON tag_suggestions (project_id, transcript_id) WHERE status = 'pending';
CREATE INDEX tag_suggestions_highlight_idx ON tag_suggestions (highlight_id) WHERE highlight_id IS NOT NULL;
CREATE INDEX tag_suggestions_tag_idx ON tag_suggestions (tag_id);
"""

DOWNGRADE = """
DROP TABLE tag_suggestions;
DROP TABLE tag_suggestion_runs;
ALTER TABLE workspaces DROP COLUMN ai_tag_suggestions;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

"""AI settings per workspace (bring your own key) and saved AI results.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per workspace that has its own AI provider settings. The API key is
-- encrypted with the server's SECRET_KEY (Fernet); key_hint keeps the last 4
-- characters so people can tell which key is set. The key itself never leaves
-- the server.
CREATE TABLE workspace_ai_settings (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    provider text NOT NULL DEFAULT 'anthropic',
    model text,
    api_key_encrypted text,
    key_hint text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Results of AI runs (themes, transcript summaries, answers), kept so they can
-- be read again without paying for another call.
CREATE TABLE ai_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    transcript_id uuid REFERENCES transcripts(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('themes', 'summary', 'answer')),
    question text,
    result jsonb NOT NULL,
    provider text NOT NULL,
    model text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_results_project_kind_idx ON ai_results (project_id, kind, created_at DESC);
CREATE INDEX ai_results_transcript_idx ON ai_results (transcript_id, created_at DESC) WHERE transcript_id IS NOT NULL;
"""

DOWNGRADE = """
DROP TABLE ai_results;
DROP TABLE workspace_ai_settings;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

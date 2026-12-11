"""Transcript access log: who opened which transcript, when, and how.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row each time someone opens a transcript's full text: the web page, the
-- JSON API, the MCP server, or a workspace export. Like audit_events there are
-- no foreign keys (the record outlives the transcript, project, workspace and
-- account), and the same guard keeps rows unchangeable for at least a year.
CREATE TABLE transcript_views (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    workspace_id uuid NOT NULL,
    project_id uuid,
    transcript_id uuid,
    transcript_title text,
    actor_id uuid,
    actor_email text,
    via text NOT NULL,
    ip text
);
CREATE INDEX transcript_views_workspace_idx ON transcript_views (workspace_id, id DESC);
CREATE INDEX transcript_views_transcript_idx ON transcript_views (transcript_id, id DESC);

CREATE TRIGGER transcript_views_no_change BEFORE UPDATE OR DELETE ON transcript_views
    FOR EACH ROW EXECUTE FUNCTION audit_events_guard();
CREATE TRIGGER transcript_views_no_truncate BEFORE TRUNCATE ON transcript_views
    FOR EACH STATEMENT EXECUTE FUNCTION audit_events_guard();
"""

DOWNGRADE = """
DROP TABLE transcript_views;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

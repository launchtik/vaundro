"""Shared research collections (master plan step 59), shared AI history, custom AI instructions and research
question templates (step 62).

``collections``: a named set of highlights from any projects of a workspace that the team keeps adding to.
``collection_items``: which highlights are in it. A highlight leaves its collections when it is deleted (CASCADE), so
the recycle bin puts it back with the highlight.

``ai_results.asked_by``: who ran a saved AI result, for the shared AI history. Older results have none.

``ai_instructions``: a workspace's own instructions for the AI (how to write, what words the team uses), added to
every AI run there. ``ai_question_templates``: research questions the team saves to ask again.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-18
"""
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE collections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    description text CHECK (length(description) <= 2000),
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX collections_name_idx ON collections (workspace_id, lower(name));

CREATE TABLE collection_items (
    collection_id uuid NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    highlight_id uuid NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
    added_by uuid REFERENCES users(id) ON DELETE SET NULL,
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, highlight_id)
);
CREATE INDEX collection_items_highlight_idx ON collection_items (highlight_id);

ALTER TABLE ai_results ADD COLUMN asked_by uuid REFERENCES users(id) ON DELETE SET NULL;
CREATE INDEX ai_results_answers_idx ON ai_results (project_id, created_at DESC) WHERE kind = 'answer';

CREATE TABLE ai_instructions (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    body text NOT NULL CHECK (length(body) <= 2000),
    updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ai_question_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    question text NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 500),
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ai_question_templates_idx ON ai_question_templates (workspace_id, lower(question));
"""

DOWNGRADE = """
DROP TABLE ai_question_templates;
DROP TABLE ai_instructions;
DROP INDEX ai_results_answers_idx;
ALTER TABLE ai_results DROP COLUMN asked_by;
DROP TABLE collection_items;
DROP TABLE collections;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

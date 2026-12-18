"""Predefined automations (master plan step 70).

``automation_settings``: one row per workspace, the owners' switches and their settings (which tag is urgent, who
hears about urgent tags and published reports, who gets the review task and after how many interviews). No row
means every automation is off.

``automation_runs``: AI work an automation queued (an interview summary for a new interview), run by a background
thread in the app on the workspace's own AI key. Holds the state and any error; never interview text.

``automation_theme_reviews``: each (project, tag) that already produced a "review these interviews" task, so it is
made once.

``notifications`` gains three kinds for automations: ``urgent`` (a highlight got the urgent tag), ``published`` (a
report was marked published) and ``review`` (a tag now appears in enough interviews to review them), pointing at the
highlight (and the tag), the report, or the tag. ``notification_prefs.email_automation`` lets a person stop the emails about them.

``tag_suggestion_runs.trigger`` gains ``automation``: tag suggestions queued after a recording is transcribed.

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-18
"""
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE automation_settings (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    summary_on_upload boolean NOT NULL DEFAULT false,
    suggest_after_transcription boolean NOT NULL DEFAULT false,
    urgent_on boolean NOT NULL DEFAULT false,
    urgent_tag_id uuid REFERENCES tags(id) ON DELETE SET NULL,
    urgent_notify text NOT NULL DEFAULT 'owners' CHECK (urgent_notify IN ('owners', 'everyone', 'person')),
    urgent_person uuid REFERENCES users(id) ON DELETE SET NULL,
    review_on boolean NOT NULL DEFAULT false,
    review_threshold integer NOT NULL DEFAULT 5 CHECK (review_threshold BETWEEN 2 AND 50),
    review_person uuid REFERENCES users(id) ON DELETE SET NULL,
    published_on boolean NOT NULL DEFAULT false,
    published_notify text NOT NULL DEFAULT 'everyone' CHECK (published_notify IN ('owners', 'everyone', 'person')),
    published_person uuid REFERENCES users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE automation_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('summary')),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed', 'skipped')),
    result_id uuid REFERENCES ai_results(id) ON DELETE SET NULL,
    error text CHECK (length(error) <= 1000),
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX automation_runs_queued ON automation_runs (created_at) WHERE status = 'queued';
CREATE INDEX automation_runs_workspace ON automation_runs (workspace_id, created_at DESC);

CREATE TABLE automation_theme_reviews (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    tag_id uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    interviews integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, tag_id)
);

ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check
    CHECK (kind IN ('mention', 'reply', 'assigned', 'urgent', 'published', 'review'));
ALTER TABLE notifications ADD COLUMN highlight_id uuid REFERENCES highlights(id) ON DELETE CASCADE;
ALTER TABLE notifications ADD COLUMN report_id uuid REFERENCES reports(id) ON DELETE CASCADE;
ALTER TABLE notifications ADD COLUMN tag_id uuid REFERENCES tags(id) ON DELETE CASCADE;
ALTER TABLE notifications ADD COLUMN transcript_ids uuid[];
ALTER TABLE notifications DROP CONSTRAINT notifications_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_check CHECK (CASE kind
    WHEN 'urgent' THEN highlight_id IS NOT NULL AND tag_id IS NOT NULL
                       AND num_nonnulls(comment_id, decision_id, report_id) = 0
    WHEN 'published' THEN report_id IS NOT NULL AND num_nonnulls(comment_id, decision_id, highlight_id, tag_id) = 0
    WHEN 'review' THEN tag_id IS NOT NULL AND num_nonnulls(comment_id, decision_id, highlight_id, report_id) = 0
    ELSE num_nonnulls(comment_id, decision_id) = 1 AND num_nonnulls(highlight_id, report_id, tag_id) = 0 END);
CREATE INDEX notifications_highlight ON notifications (highlight_id) WHERE highlight_id IS NOT NULL;
CREATE INDEX notifications_report ON notifications (report_id) WHERE report_id IS NOT NULL;

ALTER TABLE notification_prefs ADD COLUMN email_automation boolean NOT NULL DEFAULT true;

ALTER TABLE tag_suggestion_runs DROP CONSTRAINT tag_suggestion_runs_trigger_check;
ALTER TABLE tag_suggestion_runs ADD CONSTRAINT tag_suggestion_runs_trigger_check
    CHECK (trigger IN ('person', 'new_interview', 'automation'));
"""

DOWNGRADE = """
DELETE FROM tag_suggestion_runs WHERE trigger = 'automation';
ALTER TABLE tag_suggestion_runs DROP CONSTRAINT tag_suggestion_runs_trigger_check;
ALTER TABLE tag_suggestion_runs ADD CONSTRAINT tag_suggestion_runs_trigger_check
    CHECK (trigger IN ('person', 'new_interview'));
ALTER TABLE notification_prefs DROP COLUMN email_automation;
DELETE FROM notifications WHERE kind IN ('urgent', 'published', 'review');
ALTER TABLE notifications DROP CONSTRAINT notifications_check;
ALTER TABLE notifications DROP COLUMN highlight_id, DROP COLUMN report_id, DROP COLUMN tag_id,
    DROP COLUMN transcript_ids;
ALTER TABLE notifications ADD CONSTRAINT notifications_check CHECK (num_nonnulls(comment_id, decision_id) = 1);
ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check;
ALTER TABLE notifications ADD CONSTRAINT notifications_kind_check CHECK (kind IN ('mention', 'reply', 'assigned'));
DROP TABLE automation_theme_reviews;
DROP TABLE automation_runs;
DROP TABLE automation_settings;
"""


def upgrade():
    op.execute(UPGRADE)


def downgrade():
    op.execute(DOWNGRADE)

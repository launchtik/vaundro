"""Onboarding progress: how far each workspace has got through the first-run steps, and when.

One row per workspace in ``workspace_onboarding``, with the time each step was first reached:
first project, first transcript, first highlight, first AI question answered, and when the
sample project was opened. Times only: no names, no text, no interview content. Database
triggers fill it in on insert into projects, transcripts, highlights and ai_results, so every
way in (web, API, imports, transcription, the demo) counts the same, and a step's time is never
moved later once set. The row goes with its workspace (ON DELETE CASCADE).

Existing workspaces are filled in from their data as it is now (deleted items can't be counted).
The rows stay in this database; nothing is sent anywhere (docs/analytics.md).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-17
"""
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

STEPS = {  # column -> (table, extra condition)
    "first_project_at": ("projects", ""),
    "first_transcript_at": ("transcripts", ""),
    "first_highlight_at": ("highlights", ""),
    "first_question_at": ("ai_results", "AND NEW.kind = 'answer'"),
}


def upgrade():
    op.execute("""
        CREATE TABLE workspace_onboarding (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
            first_project_at timestamptz,
            first_transcript_at timestamptz,
            first_highlight_at timestamptz,
            first_question_at timestamptz,
            sample_opened_at timestamptz
        )""")
    for col, (table, cond) in STEPS.items():
        ws = "NEW.workspace_id" if table == "projects" else \
            "(SELECT workspace_id FROM projects WHERE id = NEW.project_id)"
        # ON CONFLICT ... WHERE col IS NULL: once a step has a time, later inserts write nothing.
        op.execute(f"""
            CREATE FUNCTION onboarding_{col}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TRUE {cond} THEN
                    INSERT INTO workspace_onboarding (workspace_id, {col}) VALUES ({ws}, now())
                    ON CONFLICT (workspace_id) DO UPDATE SET {col} = EXCLUDED.{col}
                    WHERE workspace_onboarding.{col} IS NULL;
                END IF;
                RETURN NULL;
            END $$""")
        op.execute(f"""CREATE TRIGGER onboarding_{col} AFTER INSERT ON {table}
                       FOR EACH ROW EXECUTE FUNCTION onboarding_{col}()""")
    op.execute("""
        INSERT INTO workspace_onboarding (workspace_id, first_project_at, first_transcript_at, first_highlight_at,
                                          first_question_at)
        SELECT w.id,
               (SELECT min(p.created_at) FROM projects p WHERE p.workspace_id = w.id),
               (SELECT min(t.created_at) FROM transcripts t JOIN projects p ON p.id = t.project_id
                 WHERE p.workspace_id = w.id),
               (SELECT min(h.created_at) FROM highlights h JOIN projects p ON p.id = h.project_id
                 WHERE p.workspace_id = w.id),
               (SELECT min(a.created_at) FROM ai_results a JOIN projects p ON p.id = a.project_id
                 WHERE p.workspace_id = w.id AND a.kind = 'answer')
        FROM workspaces w""")


def downgrade():
    for col, (table, _) in STEPS.items():
        op.execute(f"DROP TRIGGER onboarding_{col} ON {table}")
        op.execute(f"DROP FUNCTION onboarding_{col}()")
    op.execute("DROP TABLE workspace_onboarding")

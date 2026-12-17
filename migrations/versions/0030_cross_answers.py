"""Questions across projects: AI answers that draw on several projects of one workspace (app/ai/cross.py).

`project_ids` lists every project whose interviews or highlights were sent to the model. An answer is shown only to
people who can see all of them, so making a project private later hides the answers that used it from anyone
who is not on it. When one of those projects is deleted, the answers that used it go too (trigger below): they
quote research that no longer exists.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-17
"""
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE cross_answers (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            asked_by uuid REFERENCES users(id) ON DELETE SET NULL,
            question text NOT NULL,
            project_ids uuid[] NOT NULL CHECK (cardinality(project_ids) > 0),
            result jsonb NOT NULL,
            provider text NOT NULL,
            model text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX cross_answers_workspace ON cross_answers (workspace_id, created_at DESC)")
    op.execute("CREATE INDEX cross_answers_projects ON cross_answers USING gin (project_ids)")
    op.execute("""
        CREATE FUNCTION cross_answers_project_gone() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM cross_answers WHERE project_ids @> ARRAY[OLD.id];
            RETURN OLD;
        END $$""")
    op.execute("""
        CREATE TRIGGER cross_answers_project_gone AFTER DELETE ON projects
        FOR EACH ROW EXECUTE FUNCTION cross_answers_project_gone()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER cross_answers_project_gone ON projects")
    op.execute("DROP FUNCTION cross_answers_project_gone()")
    op.execute("DROP TABLE cross_answers")

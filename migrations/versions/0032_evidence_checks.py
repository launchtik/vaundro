"""Evidence checks: a claim or a decision note weighed against the research by the AI (app/ai/evidence.py).

Like cross_answers (0030): `project_ids` lists every project whose material was sent to the model, a check is shown
only to people who can see all of them, and deleting one of those projects deletes the checks that used it (trigger
below). A check started from a decision note keeps the note's id; deleting the note only clears it.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-17
"""
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE evidence_checks (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            asked_by uuid REFERENCES users(id) ON DELETE SET NULL,
            decision_id uuid REFERENCES decisions(id) ON DELETE SET NULL,
            claim text NOT NULL,
            project_ids uuid[] NOT NULL CHECK (cardinality(project_ids) > 0),
            result jsonb NOT NULL,
            provider text NOT NULL,
            model text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX evidence_checks_workspace ON evidence_checks (workspace_id, created_at DESC)")
    op.execute("CREATE INDEX evidence_checks_decision ON evidence_checks (decision_id) WHERE decision_id IS NOT NULL")
    op.execute("CREATE INDEX evidence_checks_projects ON evidence_checks USING gin (project_ids)")
    op.execute("""
        CREATE FUNCTION evidence_checks_project_gone() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM evidence_checks WHERE project_ids @> ARRAY[OLD.id];
            RETURN OLD;
        END $$""")
    op.execute("""
        CREATE TRIGGER evidence_checks_project_gone AFTER DELETE ON projects
        FOR EACH ROW EXECUTE FUNCTION evidence_checks_project_gone()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER evidence_checks_project_gone ON projects")
    op.execute("DROP FUNCTION evidence_checks_project_gone()")
    op.execute("DROP TABLE evidence_checks")

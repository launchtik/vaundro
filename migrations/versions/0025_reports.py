"""Research reports (app/reports.py): a write-up built from a project's highlights, exported as PDF.

- reports: one per write-up, in a project. The free-text sections are kept as plain text.
- report_findings: the findings, in order. Each finding's quotes are its evidence.
- report_quotes: a highlight used in a report, under a finding (or in the report's own quotes when finding_id is
  NULL), as evidence for it ("supports") or against it ("contradicts"). The quote's words, interview and
  participant are copied in when it is added, so a report still reads correctly after the highlight is deleted;
  highlight_id then becomes NULL and the page says the quote was removed from the project.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-17
"""
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE reports (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            title text NOT NULL,
            summary text NOT NULL DEFAULT '',
            objectives text NOT NULL DEFAULT '',
            limitations text NOT NULL DEFAULT '',
            recommendations text NOT NULL DEFAULT '',
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX reports_project ON reports (project_id, updated_at DESC)")
    op.execute("""
        CREATE TABLE report_findings (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
            position integer NOT NULL,
            title text NOT NULL,
            body text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX report_findings_report ON report_findings (report_id, position)")
    op.execute("""
        CREATE TABLE report_quotes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
            finding_id uuid REFERENCES report_findings(id) ON DELETE CASCADE,
            highlight_id uuid REFERENCES highlights(id) ON DELETE SET NULL,
            stance text NOT NULL DEFAULT 'supports' CHECK (stance IN ('supports', 'contradicts')),
            position integer NOT NULL,
            quote text NOT NULL,
            transcript_title text,
            participant text,
            interview_date date,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX report_quotes_report ON report_quotes (report_id, finding_id, position)")
    op.execute("CREATE INDEX report_quotes_highlight ON report_quotes (highlight_id)")
    # A highlight is used at most once per place (a finding, or the report's own quotes).
    op.execute("""CREATE UNIQUE INDEX report_quotes_once ON report_quotes (report_id, finding_id, highlight_id)
                  NULLS NOT DISTINCT WHERE highlight_id IS NOT NULL""")


def downgrade():
    op.execute("DROP TABLE report_quotes")
    op.execute("DROP TABLE report_findings")
    op.execute("DROP TABLE reports")

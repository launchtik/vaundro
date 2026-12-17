"""Decision notes (app/decisions.py): what a team decided, when and by whom, and the evidence behind it.

- decisions: one per decision, in a project. status is proposed, decided, implemented or revisited. decided_on and
  decided_by say when the call was made and by whom (free text: the person who decided may not have an account).
  owner_id is the colleague who follows it up (Team and Business). evidence_checked_at is when someone last went
  through the new highlights that match the decision's tags, so the page only offers ones added after that.
- decision_evidence: a highlight behind the decision, for it ("supports") or against it ("contradicts"). As with
  report quotes, the words, interview and participant are copied in when it is added; highlight_id becomes NULL if
  the highlight is deleted, and the page shows the copy, marked as removed.
- decision_links: a report, or one finding in a report, the decision rests on. The titles are copied in too, so a
  deleted report or finding still reads as what it was.
- decision_events: the decision's history (created, status changes, owner changes), who did it and when.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-17
"""
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE decisions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            title text NOT NULL,
            question text NOT NULL DEFAULT '',
            outcome text NOT NULL DEFAULT '',
            rationale text NOT NULL DEFAULT '',
            status text NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'decided', 'implemented', 'revisited')),
            decided_on date,
            decided_by text,
            owner_id uuid REFERENCES users(id) ON DELETE SET NULL,
            evidence_checked_at timestamptz,
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX decisions_project ON decisions (project_id, updated_at DESC)")
    op.execute("""
        CREATE TABLE decision_evidence (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            decision_id uuid NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            highlight_id uuid REFERENCES highlights(id) ON DELETE SET NULL,
            stance text NOT NULL DEFAULT 'supports' CHECK (stance IN ('supports', 'contradicts')),
            position integer NOT NULL,
            quote text NOT NULL,
            transcript_title text,
            participant text,
            interview_date date,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX decision_evidence_decision ON decision_evidence (decision_id, position)")
    op.execute("CREATE INDEX decision_evidence_highlight ON decision_evidence (highlight_id)")
    op.execute("""CREATE UNIQUE INDEX decision_evidence_once ON decision_evidence (decision_id, highlight_id)
                  WHERE highlight_id IS NOT NULL""")
    op.execute("""
        CREATE TABLE decision_links (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            decision_id uuid NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            report_id uuid REFERENCES reports(id) ON DELETE SET NULL,
            finding_id uuid REFERENCES report_findings(id) ON DELETE SET NULL,
            report_title text NOT NULL,
            finding_title text,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX decision_links_decision ON decision_links (decision_id, created_at)")
    op.execute("CREATE INDEX decision_links_report ON decision_links (report_id)")
    op.execute("CREATE INDEX decision_links_finding ON decision_links (finding_id)")
    op.execute("""
        CREATE TABLE decision_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            decision_id uuid NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('created', 'status', 'owner')),
            status text,
            detail text,
            actor_id uuid REFERENCES users(id) ON DELETE SET NULL,
            actor_name text,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX decision_events_decision ON decision_events (decision_id, created_at)")


def downgrade():
    op.execute("DROP TABLE decision_events")
    op.execute("DROP TABLE decision_links")
    op.execute("DROP TABLE decision_evidence")
    op.execute("DROP TABLE decisions")

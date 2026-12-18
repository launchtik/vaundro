"""Conversion funnel (master plan step 39): two more times on ``workspace_onboarding``.

``first_own_transcript_at``: the first interview the team added itself. ``first_transcript_at`` also fires for the
six interviews the "Open a sample project" button loads, so it can't tell a team that tried the sample from one
that brought its own. The button's request sets ``vaundro.sample`` for its transaction
(``set_config('vaundro.sample', 'on', true)``) and this trigger skips those inserts.

``first_paid_at``: when a payment for the workspace's plan first went through (a Polar order that was paid, even if
refunded later). Written from Python (``onboarding.note_paid``) when Polar's webhooks arrive and when a workspace is
put on a plan that has already been paid for; never moved once set.

Times only, as before: no names, no text, nothing about a person. Existing workspaces are filled in from their data
(sample-named projects left out of the first own interview).

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-18
"""
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

PAID_ORDER = "o.status IN ('paid', 'refunded', 'partially_refunded') AND o.total_amount > 0"


def upgrade():
    op.execute("""
        ALTER TABLE workspace_onboarding
            ADD COLUMN first_own_transcript_at timestamptz,
            ADD COLUMN first_paid_at timestamptz""")
    op.execute("""
        CREATE FUNCTION onboarding_first_own_transcript_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF coalesce(current_setting('vaundro.sample', true), '') <> 'on' THEN
                INSERT INTO workspace_onboarding (workspace_id, first_own_transcript_at)
                VALUES ((SELECT workspace_id FROM projects WHERE id = NEW.project_id), now())
                ON CONFLICT (workspace_id) DO UPDATE SET first_own_transcript_at = EXCLUDED.first_own_transcript_at
                WHERE workspace_onboarding.first_own_transcript_at IS NULL;
            END IF;
            RETURN NULL;
        END $$""")
    op.execute("""CREATE TRIGGER onboarding_first_own_transcript_at AFTER INSERT ON transcripts
                  FOR EACH ROW EXECUTE FUNCTION onboarding_first_own_transcript_at()""")
    op.execute("""
        UPDATE workspace_onboarding wo SET first_own_transcript_at = x.t
        FROM (SELECT p.workspace_id, min(t.created_at) AS t FROM transcripts t JOIN projects p ON p.id = t.project_id
              WHERE p.name <> 'Sample study: invoicing interviews' GROUP BY p.workspace_id) x
        WHERE x.workspace_id = wo.workspace_id""")
    op.execute(f"""
        INSERT INTO workspace_onboarding (workspace_id, first_paid_at)
        SELECT w.id, GREATEST(min(coalesce(o.ordered_at, o.created_at)), w.created_at)
        FROM workspaces w JOIN billing_orders o ON o.billing_subscription_id = w.billing_subscription_id
        WHERE {PAID_ORDER}
        GROUP BY w.id
        ON CONFLICT (workspace_id) DO UPDATE SET first_paid_at = EXCLUDED.first_paid_at
        WHERE workspace_onboarding.first_paid_at IS NULL""")


def downgrade():
    op.execute("DROP TRIGGER onboarding_first_own_transcript_at ON transcripts")
    op.execute("DROP FUNCTION onboarding_first_own_transcript_at()")
    op.execute("ALTER TABLE workspace_onboarding DROP COLUMN first_own_transcript_at, DROP COLUMN first_paid_at")

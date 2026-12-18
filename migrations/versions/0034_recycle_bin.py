"""Recycle bin and version history (app/recycle_bin.py, app/versions.py).

- bin_items: something deleted from a workspace (a project, interview, highlight, tag, report or decision note),
  kept so it can be brought back until purge_after (BIN_DAYS after deletion, 30 by default), then deleted for
  good. snapshot holds the deleted rows and everything that went with them (an interview's highlights, a
  project's interviews, reports and tags ...) as they were, plus the links that pointed at them, so a restore
  puts them back with the same ids. project_id has no foreign key: the project may itself be in the bin.
  private_project and project_people say who could see the item when it was deleted (a private project's
  people), for while its project isn't there to ask. Deleting the workspace deletes its bin.
- report_versions, decision_versions: the saved states of a report or decision note, newest last. A person's
  edits within a few minutes share one version. Each existing report and decision gets a first version here,
  so its state from before version history existed can be brought back.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-17
"""
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE bin_items (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            project_id uuid,
            kind text NOT NULL CHECK (kind IN ('project', 'transcript', 'highlight', 'tag', 'report', 'decision')),
            item_id uuid NOT NULL,
            title text NOT NULL,
            detail text,
            private_project boolean NOT NULL DEFAULT false,
            project_people uuid[] NOT NULL DEFAULT '{}',
            snapshot jsonb NOT NULL,
            deleted_by uuid REFERENCES users(id) ON DELETE SET NULL,
            deleted_at timestamptz NOT NULL DEFAULT now(),
            purge_after timestamptz NOT NULL
        )""")
    op.execute("CREATE INDEX bin_items_workspace ON bin_items (workspace_id, deleted_at DESC)")
    op.execute("CREATE INDEX bin_items_purge ON bin_items (purge_after)")
    op.execute("CREATE INDEX bin_items_item ON bin_items (item_id)")
    for kind, table in (("report", "reports"), ("decision", "decisions")):
        op.execute(f"""
            CREATE TABLE {kind}_versions (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                {kind}_id uuid NOT NULL REFERENCES {table}(id) ON DELETE CASCADE,
                snapshot jsonb NOT NULL,
                note text,
                saved_by uuid REFERENCES users(id) ON DELETE SET NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                saved_at timestamptz NOT NULL DEFAULT now()
            )""")
        op.execute(f"CREATE INDEX {kind}_versions_item ON {kind}_versions ({kind}_id, saved_at)")
    # A first version of everything that already exists (same shape as app/versions.py snapshot()).
    op.execute("""
        INSERT INTO report_versions (report_id, snapshot, note, created_at, saved_at)
        SELECT r.id, jsonb_build_object(
            'item', to_jsonb(r) - 'updated_at',
            'findings', COALESCE((SELECT jsonb_agg(to_jsonb(f) ORDER BY f.position) FROM report_findings f
                                  WHERE f.report_id = r.id), '[]'::jsonb),
            'quotes', COALESCE((SELECT jsonb_agg(to_jsonb(q) ORDER BY q.position) FROM report_quotes q
                                WHERE q.report_id = r.id), '[]'::jsonb)),
            'As it was when version history started', r.updated_at, r.updated_at
        FROM reports r""")
    op.execute("""
        INSERT INTO decision_versions (decision_id, snapshot, note, created_at, saved_at)
        SELECT d.id, jsonb_build_object(
            'item', to_jsonb(d) - 'updated_at',
            'evidence', COALESCE((SELECT jsonb_agg(to_jsonb(e) ORDER BY e.position) FROM decision_evidence e
                                  WHERE e.decision_id = d.id), '[]'::jsonb),
            'links', COALESCE((SELECT jsonb_agg(to_jsonb(l) ORDER BY l.created_at, l.id) FROM decision_links l
                               WHERE l.decision_id = d.id), '[]'::jsonb)),
            'As it was when version history started', d.updated_at, d.updated_at
        FROM decisions d""")


def downgrade():
    op.execute("DROP TABLE decision_versions")
    op.execute("DROP TABLE report_versions")
    op.execute("DROP TABLE bin_items")

"""Version history for interviews and tags (master plan step 66), and scheduled workspace exports (step 67).

- transcript_versions, tag_versions: the saved states of an interview (title, participant, date, recording link,
  text and timed lines, plus where each highlight sat in that text) and of a tag (name, colour, description and
  the highlights it was on), like report_versions (migration 0034). Each existing interview and tag gets a
  first version, so its state from before version history existed can be brought back.
- export_schedules: one row per workspace whose owners asked for regular exports: how often (week or month), and
  next_run_at, which the background run claims with an UPDATE so two servers never make the same export.
- scheduled_exports: the zip files the schedule made, kept for owners to download (the newest few per workspace).
  They hold the workspace's research, so they go with the workspace (CASCADE). transcript_ids lists the
  interviews in the file, so each download is recorded in the transcript access log.
- export_emails: the owners who want an email when a scheduled export is ready (a link only, never content).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-18
"""
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade():
    for kind, table in (("transcript", "transcripts"), ("tag", "tags")):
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
    # First versions, in the shape app/versions.py snapshot() makes.
    op.execute("""
        INSERT INTO transcript_versions (transcript_id, snapshot, note, created_at, saved_at)
        SELECT t.id, jsonb_build_object(
            'item', to_jsonb(t) - 'updated_at' - 'search',
            'highlights', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', h.id, 'start_offset', h.start_offset,
                                        'end_offset', h.end_offset, 'start_ms', h.start_ms, 'end_ms', h.end_ms,
                                        'text', h.text) ORDER BY h.start_offset NULLS LAST, h.id)
                                    FROM highlights h WHERE h.transcript_id = t.id), '[]'::jsonb)),
            'As it was when version history started', t.updated_at, t.updated_at
        FROM transcripts t""")
    op.execute("""
        INSERT INTO tag_versions (tag_id, snapshot, note, created_at, saved_at)
        SELECT g.id, jsonb_build_object(
            'item', to_jsonb(g),
            'highlights', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', h.id, 'project_id', h.project_id)
                                                     ORDER BY h.id)
                                    FROM highlight_tags ht JOIN highlights h ON h.id = ht.highlight_id
                                    WHERE ht.tag_id = g.id), '[]'::jsonb)),
            'As it was when version history started', g.created_at, g.created_at
        FROM tags g""")

    op.execute("""
        CREATE TABLE export_schedules (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
            every text NOT NULL CHECK (every IN ('week', 'month')),
            next_run_at timestamptz NOT NULL,
            last_run_at timestamptz,
            last_error text,
            set_by uuid REFERENCES users(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX export_schedules_due ON export_schedules (next_run_at)")
    op.execute("""
        CREATE TABLE scheduled_exports (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            filename text NOT NULL,
            data bytea NOT NULL,
            size_bytes bigint NOT NULL,
            sha256 text NOT NULL,
            transcripts integer NOT NULL DEFAULT 0,
            transcript_ids uuid[] NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX scheduled_exports_workspace ON scheduled_exports (workspace_id, created_at DESC)")
    op.execute("""
        CREATE TABLE export_emails (
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, workspace_id)
        )""")


def downgrade():
    op.execute("DROP TABLE export_emails")
    op.execute("DROP TABLE scheduled_exports")
    op.execute("DROP TABLE export_schedules")
    op.execute("DROP TABLE tag_versions")
    op.execute("DROP TABLE transcript_versions")

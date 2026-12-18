"""Duplicate-safe imports (master plan step 84a).

``import_batches``: one row for each upload of interviews or Dovetail CSV import, with its report (what was imported,
skipped as a duplicate, failed and with why, and which highlights could not be placed in an interview). An import
that needs a decision first (a file that looks like an interview already in the project, or a preview someone asked
for) waits with status ``preview``; its files wait in ``import_staged_files`` until it is imported or cancelled, and
for a day at most. ``transcripts``, ``highlights`` and ``tags`` remember the import that made them, so a whole batch
can be undone (into the recycle bin).

``transcripts.body_hash``: the text with spaces and case evened out, hashed by Postgres itself, so an interview
uploaded twice is found however its line breaks came out.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-18
"""
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE import_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('interviews', 'dovetail_csv')),
    label text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'done' CHECK (status IN ('preview', 'done', 'undone', 'cancelled')),
    report jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    undone_by uuid REFERENCES users(id) ON DELETE SET NULL,
    undone_at timestamptz
);
CREATE INDEX import_batches_project_idx ON import_batches (project_id, created_at DESC);

CREATE TABLE import_staged_files (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
    position integer NOT NULL,
    filename text NOT NULL,
    data bytea NOT NULL,
    title text,
    participant text,
    interview_date date,
    pasted boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch_id, position)
);

ALTER TABLE transcripts ADD COLUMN import_batch_id uuid REFERENCES import_batches(id) ON DELETE SET NULL;
ALTER TABLE highlights ADD COLUMN import_batch_id uuid REFERENCES import_batches(id) ON DELETE SET NULL;
ALTER TABLE tags ADD COLUMN import_batch_id uuid REFERENCES import_batches(id) ON DELETE SET NULL;
CREATE INDEX transcripts_import_batch_idx ON transcripts (import_batch_id) WHERE import_batch_id IS NOT NULL;
CREATE INDEX highlights_import_batch_idx ON highlights (import_batch_id) WHERE import_batch_id IS NOT NULL;
CREATE INDEX tags_import_batch_idx ON tags (import_batch_id) WHERE import_batch_id IS NOT NULL;

ALTER TABLE transcripts ADD COLUMN body_hash text
    GENERATED ALWAYS AS (md5(lower(btrim(regexp_replace(body, '\s+', ' ', 'g'))))) STORED;
CREATE INDEX transcripts_body_hash_idx ON transcripts (project_id, body_hash);
"""

DOWNGRADE = """
DROP INDEX IF EXISTS transcripts_body_hash_idx;
ALTER TABLE transcripts DROP COLUMN IF EXISTS body_hash;
ALTER TABLE tags DROP COLUMN IF EXISTS import_batch_id;
ALTER TABLE highlights DROP COLUMN IF EXISTS import_batch_id;
ALTER TABLE transcripts DROP COLUMN IF EXISTS import_batch_id;
DROP TABLE IF EXISTS import_staged_files;
DROP TABLE IF EXISTS import_batches;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

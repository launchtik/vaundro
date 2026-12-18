"""Search by meaning (master plan step 64, app/meaning.py).

``workspaces.meaning_search``: 'built_in' (the default: the bge-small-en-v1.5 model on this server), 'own_key' (the
workspace's own OpenAI-compatible or Azure AI server, with ``meaning_model`` naming its embeddings model) or 'off'.

``meaning_items``: one interview or one highlight that has been turned into vectors, and the model that did it.
``meaning_vectors``: the vectors, one per passage of an interview (start/end offsets into ``transcripts.body``) or
one per highlight. Triggers delete an interview's or a highlight's item when its words change, so search never
points at offsets in text that has since changed, and redacted words leave the vectors at once; the background
indexer then makes new ones.

The vectors need the pgvector extension. Railway's Postgres image and the ``pgvector/pgvector`` image have it; the
official ``postgres`` image doesn't. Without it this migration creates the extension-free parts only, search by
meaning stays off, and word search works as before. ``vaundro meaning setup`` adds the rest later, once pgvector
is installed (it runs ``VECTOR_SQL`` below).

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-18
"""
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE workspaces ADD COLUMN meaning_search text NOT NULL DEFAULT 'built_in'
    CHECK (meaning_search IN ('built_in', 'own_key', 'off'));
ALTER TABLE workspaces ADD COLUMN meaning_model text CHECK (length(meaning_model) <= 200);

-- pgvector, where the server has it. A server without it (or a role that can't add it) keeps going without.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        BEGIN
            CREATE EXTENSION IF NOT EXISTS vector;
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'pgvector is installed but could not be enabled: search by meaning stays off';
        END;
    END IF;
END $$;
"""

# Also run by app/meaning.py's setup() when pgvector is added after this migration.
VECTOR_SQL = """
CREATE TABLE IF NOT EXISTS meaning_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    transcript_id uuid REFERENCES transcripts(id) ON DELETE CASCADE,
    highlight_id uuid REFERENCES highlights(id) ON DELETE CASCADE,
    model text NOT NULL,
    passages integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((transcript_id IS NULL) <> (highlight_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS meaning_items_transcript_uq ON meaning_items (transcript_id) WHERE transcript_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS meaning_items_highlight_uq ON meaning_items (highlight_id) WHERE highlight_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS meaning_items_workspace_idx ON meaning_items (workspace_id, model);

CREATE TABLE IF NOT EXISTS meaning_vectors (
    id bigserial PRIMARY KEY,
    item_id uuid NOT NULL REFERENCES meaning_items(id) ON DELETE CASCADE,
    start_offset integer CHECK (start_offset >= 0),
    end_offset integer CHECK (end_offset > start_offset),
    start_ms integer,
    vec vector NOT NULL
);
CREATE INDEX IF NOT EXISTS meaning_vectors_item_idx ON meaning_vectors (item_id);

CREATE OR REPLACE FUNCTION meaning_forget_transcript() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    DELETE FROM meaning_items WHERE transcript_id = NEW.id;
    RETURN NEW;
END $f$;
DROP TRIGGER IF EXISTS meaning_forget_transcript ON transcripts;
CREATE TRIGGER meaning_forget_transcript AFTER UPDATE OF body ON transcripts
    FOR EACH ROW WHEN (OLD.body IS DISTINCT FROM NEW.body) EXECUTE FUNCTION meaning_forget_transcript();

CREATE OR REPLACE FUNCTION meaning_forget_highlight() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    DELETE FROM meaning_items WHERE highlight_id = NEW.id;
    RETURN NEW;
END $f$;
DROP TRIGGER IF EXISTS meaning_forget_highlight ON highlights;
CREATE TRIGGER meaning_forget_highlight AFTER UPDATE OF text, note ON highlights
    FOR EACH ROW WHEN (OLD.text IS DISTINCT FROM NEW.text OR OLD.note IS DISTINCT FROM NEW.note)
    EXECUTE FUNCTION meaning_forget_highlight();
"""

DOWNGRADE = """
DROP TRIGGER IF EXISTS meaning_forget_transcript ON transcripts;
DROP TRIGGER IF EXISTS meaning_forget_highlight ON highlights;
DROP FUNCTION IF EXISTS meaning_forget_transcript();
DROP FUNCTION IF EXISTS meaning_forget_highlight();
DROP TABLE IF EXISTS meaning_vectors;
DROP TABLE IF EXISTS meaning_items;
ALTER TABLE workspaces DROP COLUMN meaning_model;
ALTER TABLE workspaces DROP COLUMN meaning_search;
"""


def upgrade() -> None:
    op.execute(UPGRADE)
    bind = op.get_bind()
    has_vector = bind.exec_driver_sql("SELECT 1 FROM pg_extension WHERE extname = 'vector'").scalar()
    if has_vector:
        op.execute(VECTOR_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE)

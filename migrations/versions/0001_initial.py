"""Initial schema: workspaces, projects, transcripts, highlights, tags, tag links, full-text search.

Revision ID: 0001
Revises:
Create Date: 2026-12-11
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE workspaces (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        varchar(200) NOT NULL,
    slug        varchar(100) NOT NULL UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE projects (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name          varchar(200) NOT NULL,
    description   text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX projects_workspace_idx ON projects (workspace_id);

-- One interview. `body` is plain text; `segments` keeps speaker/time cues
-- (e.g. from a VTT file) as [{"start_ms", "end_ms", "speaker", "text", "offset"}].
CREATE TABLE transcripts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title           varchar(300) NOT NULL,
    participant     varchar(200),
    interview_date  date,
    source          varchar(40) NOT NULL DEFAULT 'paste',  -- paste | upload | dovetail_csv | zoom | ...
    source_ref      text,                                  -- id/filename in the source system
    body            text NOT NULL,
    segments        jsonb,
    search          tsvector GENERATED ALWAYS AS (
                        setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
                        setweight(to_tsvector('english', coalesce(participant, '')), 'B') ||
                        setweight(to_tsvector('english', body), 'C')
                    ) STORED,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX transcripts_project_idx ON transcripts (project_id);
CREATE INDEX transcripts_search_idx ON transcripts USING gin (search);

-- A marked passage. Offsets are character offsets into transcripts.body.
-- transcript_id is nullable so imported quotes without a position can still be kept.
CREATE TABLE highlights (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id     uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    transcript_id  uuid REFERENCES transcripts(id) ON DELETE CASCADE,
    start_offset   integer,
    end_offset     integer,
    start_ms       integer,
    end_ms         integer,
    text           text NOT NULL,
    note           text,
    source         varchar(40) NOT NULL DEFAULT 'manual',  -- manual | ai | dovetail_csv | ...
    search         tsvector GENERATED ALWAYS AS (
                       setweight(to_tsvector('english', text), 'A') ||
                       setweight(to_tsvector('english', coalesce(note, '')), 'B')
                   ) STORED,
    created_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT highlights_offsets_ck CHECK (
        (start_offset IS NULL AND end_offset IS NULL)
        OR (start_offset >= 0 AND end_offset > start_offset)
    ),
    CONSTRAINT highlights_offsets_need_transcript_ck CHECK (start_offset IS NULL OR transcript_id IS NOT NULL)
);
CREATE INDEX highlights_project_idx ON highlights (project_id);
CREATE INDEX highlights_transcript_idx ON highlights (transcript_id);
CREATE INDEX highlights_search_idx ON highlights USING gin (search);

-- project_id NULL = workspace-wide tag; otherwise a project tag.
CREATE TABLE tags (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id    uuid REFERENCES projects(id) ON DELETE CASCADE,
    name          varchar(120) NOT NULL,
    color         varchar(7),
    description   text,
    created_at    timestamptz NOT NULL DEFAULT now()
);
-- Case-insensitive unique name per scope (NULLS NOT DISTINCT needs Postgres 15+).
CREATE UNIQUE INDEX tags_scope_name_uq ON tags (workspace_id, project_id, lower(name)) NULLS NOT DISTINCT;

CREATE TABLE highlight_tags (
    highlight_id  uuid NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
    tag_id        uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (highlight_id, tag_id)
);
CREATE INDEX highlight_tags_tag_idx ON highlight_tags (tag_id);
"""

DOWNGRADE = """
DROP TABLE highlight_tags;
DROP TABLE tags;
DROP TABLE highlights;
DROP TABLE transcripts;
DROP TABLE projects;
DROP TABLE workspaces;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

# CLAUDE.md

Open-source customer interview repository (a self-hostable Dovetail alternative).
Product name: Vaundro (picked by Donghwa on 11 Dec 2026). The name appears in
`app/config.py` (`app_name`), `pyproject.toml` and `README.md`.

## Stack

- Python 3.12+, FastAPI, SQLAlchemy 2.0 (sync, psycopg 3), Alembic
- Postgres 15+ (16 in docker-compose). Full-text search uses generated
  `tsvector` columns + GIN indexes; `NULLS NOT DISTINCT` needs 15+.
- Later: FastMCP for the MCP server, a simple web front end (keep it light:
  server-rendered or a small SPA; decide in week 2).
- Hosting target: Hetzner or Railway. Docker image runs `alembic upgrade head` on start.

## Layout

- `app/main.py` app + router wiring, `/healthz`
- `app/api/workspaces.py` workspaces, projects, tags
- `app/api/projects.py` transcripts (paste/upload), highlights, tag links, search
- `app/importers/` source parsers (`vtt.py` today; `dovetail_csv.py` next)
- `app/models.py` ORM; `migrations/versions/` is the schema source of truth
  (plain SQL via `op.execute`; add new numbered revisions, never edit 0001 after release)
- `tests/` run against a real Postgres: set `TEST_DATABASE_URL` (the suite wipes that DB)

## Data model

workspaces → projects → transcripts → highlights; tags belong to a workspace
(`project_id` NULL = workspace tag, set = project tag); `highlight_tags` links them.
Highlights store character offsets into `transcripts.body`; `transcript_id` and
offsets may be NULL for imported quotes that have no position (Dovetail CSV).
`transcripts.segments` keeps VTT cues `{start_ms, end_ms, speaker, text, offset, length}`.

## v0.1 scope (launch ~12 Jan 2027)

In: workspaces/projects, transcript paste + upload, Dovetail CSV importer,
meeting-recorder transcript import (VTT/TXT), tags, highlights, search,
AI themes/summaries/Q&A on the user's own key, MCP server, Docker self-host,
README with comparison table.

Out: storing audio/video, running transcription, accounts/billing (hosted plan
comes in Feb), AI "digital twins".

## Dovetail import (decided 2026-12-11)

Dovetail has no portable full export (`.dovetailproject` is unreadable outside
Dovetail). What users can get: per-project CSVs (data, highlights, tags, Docs),
transcripts as VTT, and the public API (`GET /v1/highlights`, `/v1/tags`,
`/v1/notes`, `note:read` scope). Plan: CSV + VTT importer first (highlights land
with `transcript_id` NULL unless their text can be matched in an imported
transcript), API-key importer second. Column names in the highlights CSV are
unverified until we see a real export; write the parser against a fixture and
keep header mapping in one dict.

## Conventions

- Keep endpoints under `/api/v1`. Validate project/workspace ownership on every
  cross-object reference (see `_project_tags`).
- No secrets in code; config via env / `.env`.
- Before calling something done: `pytest` passes against Postgres.

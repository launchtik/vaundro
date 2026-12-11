# CLAUDE.md

Open-source customer interview repository (a self-hostable Dovetail alternative).
Product name: Vaundro (picked by Donghwa on 11 Dec 2026). The name appears in
`app/config.py` (`app_name`), `pyproject.toml` and `README.md`.

## Stack

- Python 3.12+, FastAPI, SQLAlchemy 2.0 (sync, psycopg 3), Alembic
- Postgres 15+ (16 in docker-compose). Full-text search uses generated
  `tsvector` columns + GIN indexes; `NULLS NOT DISTINCT` needs 15+.
- Web UI: server-rendered Jinja templates (`app/templates/`), plain forms, one
  script (`app/static/transcript.js`) for turning a text selection into offsets.
  Chosen over an SPA so self-hosting stays one container with no Node build.
- Later: FastMCP for the MCP server.
- Hosting target: Hetzner or Railway. Docker image runs `alembic upgrade head` on start.

## Layout

- `app/main.py` app + router wiring, `/healthz`, static files
- `app/api/workspaces.py` workspaces, projects, tags (CRUD, counts), workspace search
- `app/api/projects.py` project, transcripts (paste/upload/batch), highlights, project search, Dovetail import
- `app/services.py` logic shared by the API and the web UI (uploads, highlights, search)
- `app/web.py` + `app/templates/` web UI; `render_body` must emit text nodes that add up to exactly `transcripts.body`
- `app/importers/` parsers: `transcripts.py` (format detection, txt/docx recorder layouts), `vtt.py` (VTT/SRT),
  `dovetail_csv.py` (header aliases in `HEADER_ALIASES`)
- `app/textmatch.py` tolerant quote matching (whitespace, case, curly quotes)
- `app/demo.py` loads `examples/sample-interviews/` (`python -m app.demo`)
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
`/v1/notes`, `note:read` scope). Built (2026-12-11): CSV + VTT importer;
highlights are anchored when the row's source names a transcript or the quote
is in exactly one transcript, else kept with `transcript_id` NULL. Re-imports
dedupe on `highlights.source_ref` (Dovetail id, or a hash of source + text).
Column names are still unverified against a real export: fix `HEADER_ALIASES`
once we see one. API-key importer is next.

## Conventions

- Keep endpoints under `/api/v1`. Validate project/workspace ownership on every
  cross-object reference (see `_project_tags`).
- No secrets in code; config via env / `.env`.
- Before calling something done: `pytest` passes against Postgres
  (`tests/test_e2e_sample_set.py` runs the whole sample set through the API and UI).
- No auth yet: every route is open. Do not expose an instance publicly until accounts land (hosted plan, Feb).

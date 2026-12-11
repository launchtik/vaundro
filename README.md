# Vaundro

The open-source customer interview repository for product teams.

Store interview transcripts, highlight what matters, tag it, search across every
interview, and ask AI questions about them using your own API key. Self-host it
for free (AGPL-3.0), or use the hosted version (coming later).

> Status: pre-alpha scaffold. Not ready for use.

## What works today

- Workspaces and projects
- Transcripts: paste text, or upload `.vtt` / `.txt` / `.md` (VTT keeps speakers and timestamps)
- Highlights on transcript text, with workspace or project tags
- Full-text search across transcripts and highlights (Postgres)

## Planned for v0.1

- Web UI
- Import from Dovetail CSV exports and meeting recorders (Zoom, Meet, Otter, Fathom, Granola)
- AI themes, summaries and Q&A on your own API key
- MCP server so Claude and other assistants can query your interviews

## Run it

```sh
docker compose up --build
# API on http://localhost:8000, docs at http://localhost:8000/docs
```

## Develop

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # point DATABASE_URL at a local Postgres 15+
alembic upgrade head
uvicorn app.main:app --reload
TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test pytest
```

## License

AGPL-3.0-or-later.

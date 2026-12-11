# Vaundro

The open-source customer interview repository for product teams.

Store interview transcripts, highlight what matters, tag it, and search across
every interview. Self-host it for free (AGPL-3.0), or use the hosted version
(coming later).

> Status: pre-alpha. The core works; AI features and accounts are not built yet.

## What works today

- **Workspaces and projects**, one project per study.
- **Transcripts**: upload one or many `.vtt`, `.srt`, `.docx`, `.txt` or `.md`
  files, or paste text. Exports from Zoom, Teams, Google Meet, Otter, Fathom,
  Granola and Dovetail keep their speakers and timestamps.
- **Highlights**: select any passage in a transcript, tag it, add a note.
- **Tags**: workspace-wide or per project, with colours and counts.
- **Search** across transcripts and highlights, in one project or the whole
  workspace, with phrases (`"too slow"`), exclusions (`-pricing`) and `or`.
  Filter to highlights with one tag.
- **Import from Dovetail**: upload the project's transcripts (`.vtt`) and its
  highlights CSV. Highlights land on their exact passage in the transcript,
  with their tags. Unknown column names can be mapped by hand, and running the
  same import twice adds nothing new.
- A web UI for all of the above, and a JSON API at `/api/v1` (docs at `/docs`).

## Planned for v0.1

- AI themes, summaries and Q&A on your own API key
- MCP server so Claude and other assistants can query your interviews

## Run it

```sh
docker compose up --build
# open http://localhost:8000 (API docs at /docs)
docker compose exec api python -m app.demo   # optional: load six sample interviews
```

## Develop

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # point DATABASE_URL at a local Postgres 15+
alembic upgrade head
uvicorn app.main:app --reload
python -m app.demo              # sample data from examples/sample-interviews
TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test pytest
```

## Importing from Dovetail

Dovetail has no full export, but each project can export its highlights as a
CSV and its transcripts as `.vtt` files.

1. In Vaundro, create a project and upload the `.vtt` files.
2. Use **Import from Dovetail** on the project page with the highlights CSV.
   Leave **Preview first** on to see what will happen before anything is saved.
3. If the preview cannot find the highlight text column, type the column names
   from your file into the mapping fields and try again.

A highlight is placed in a transcript when the CSV row names that transcript
(matching its title or file name) or when its quote appears in exactly one
transcript. Others are kept as unlinked highlights with their source noted.

## License

AGPL-3.0-or-later.

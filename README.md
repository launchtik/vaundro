# Vaundro

The open-source customer interview repository for product teams.

Store interview transcripts, highlight what matters, tag it, and search across
every interview. Self-host it for free (AGPL-3.0), or use the hosted version
(coming later).

> Status: pre-alpha. The core, AI analysis and the MCP server work; accounts are not built yet,
> so don't expose an instance to the internet.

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
- **AI analysis on your own API key** (see below): themes across a project's
  highlights, interview summaries, and questions answered with cited quotes.
- **MCP server** so Claude and other assistants can read your interviews.
- A web UI for all of the above, and a JSON API at `/api/v1` (docs at `/docs`).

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

## AI analysis

Vaundro calls the AI provider with **your** API key; nothing goes through us.
Anthropic's Claude is supported today (default model `claude-opus-5-5`); the
provider sits behind a small interface (`app/ai/providers.py`) so
OpenAI-compatible endpoints can be added.

- **Themes**: groups a project's highlights into themes. Save a theme as a tag
  in one click.
- **Summary**: a short summary of one interview with key points, each backed by
  a quote you can jump to or save as a highlight.
- **Ask**: a question across a project's interviews, answered with numbered
  citations to the exact passages.

Quotes are checked against the transcript; one the model got wrong is shown
with a warning instead of being linked. Transcript text is sent to the model as
data, never as instructions.

Set it up either way:

1. **Per workspace**: open the workspace page, **AI settings**, and paste a key.
   Keys are encrypted at rest with `SECRET_KEY` (required for this), never shown
   again (only the last four characters) and never logged.
2. **Server-wide**: set `AI_API_KEY` (or `ANTHROPIC_API_KEY`) in the environment.
   A workspace key wins over the server key.

| Variable | Default | Meaning |
|---|---|---|
| `SECRET_KEY` | none | Encrypts saved workspace keys. Set a long random value and keep it. |
| `AI_PROVIDER` | `anthropic` | `anthropic`, or `fake` for offline demos and tests |
| `AI_API_KEY` | none | Server-wide key (falls back to `ANTHROPIC_API_KEY`) |
| `AI_MODEL` | `claude-opus-5-5` | Model id |
| `AI_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `AI_MAX_INPUT_CHARS` | `400000` | Largest amount of text sent in one request |

For the Opus and Sonnet 5 family models, requests the model declines are
retried once on a fallback model chosen by Anthropic (server-side fallback).
Each run costs what your provider charges for its tokens; results are saved,
so viewing them again is free.

## Use your interviews from Claude (MCP)

`python -m app.mcp_server` is a read-only [MCP](https://modelcontextprotocol.io)
server. It gives an assistant these tools: `list_projects`, `list_transcripts`,
`search`, `get_transcript`, `list_tags` and `get_highlights` (optionally by
tag). It never changes data and never calls an AI provider.

**Claude Code**, with Vaundro running in Docker:

```sh
claude mcp add vaundro -- docker compose -f /path/to/vaundro/docker-compose.yml exec -T api python -m app.mcp_server
```

**Claude Desktop**: add this to `claude_desktop_config.json` (Settings,
Developer, Edit config) and restart Claude:

```json
{
  "mcpServers": {
    "vaundro": {
      "command": "docker",
      "args": ["compose", "-f", "/path/to/vaundro/docker-compose.yml", "exec", "-T", "api", "python", "-m", "app.mcp_server"]
    }
  }
}
```

Without Docker, point the command at your virtualenv instead, for example
`/path/to/vaundro/.venv/bin/vaundro-mcp` with `DATABASE_URL` set in `env`.

To serve it over HTTP instead (`http://localhost:8001/mcp`), run
`python -m app.mcp_server --http --port 8001`. There is no authentication yet,
so keep it on localhost or a private network.

Then ask things like *"What did people in the invoicing study say about bank
connections? Quote them."*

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

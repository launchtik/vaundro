# Vaundro

**The open-source customer interview repository for product teams.**

Upload interview transcripts, highlight and tag the quotes that matter, search
across every interview, and ask AI questions on your own API key. Claude can
read it all through the built-in MCP server. Self-host it for free under
AGPL-3.0; a hosted version is on the way.

<!-- DEMO GIF: replace with docs/demo.gif once recorded (20-30 s, see the launch shot list) -->
<p align="center"><em>Demo GIF coming soon</em></p>

> Status: pre-alpha. Transcripts, highlights, tags, search, AI analysis and the
> MCP server work. There are no user accounts yet, so run it on your own
> machine or a private network, not on the open internet.

## Why Vaundro

Research tools have moved to annual contracts, sales calls and AI credits.
Vaundro keeps your interviews on a server you control, sends them only to the
AI provider you choose with your own key, and costs nothing to run yourself.

| | **Vaundro** | Dovetail | Condens | Marvin |
|---|---|---|---|---|
| **Price** | Free to self-host. Hosted: $19 / $59 / $129 per workspace per month (planned) | No free plan listed. Bronze: $4,800/year for 5 users plus credits at 15¢ each ("coming soon"). Silver and Gold: talk to sales | Lite €15/month (€165/year), extra contributors €15/month. Business €500/month billed yearly. Enterprise: contact sales | Free plan (core features). Starter, Pro and Enterprise: prices not published, book a demo |
| **Self-hosting** | Yes, one `docker compose up` | Not listed¹ | Not listed¹ (EU or US cloud hosting) | Not listed¹ |
| **Your own AI key** | Yes (Anthropic today; OpenAI-compatible providers planned) | Not listed¹ (Gold lets you choose the LLM provider) | Not listed¹ (Enterprise can connect a company LLM via MCP) | Not listed¹ |
| **Open source** | Yes, AGPL-3.0 | No | No | No |
| **MCP server** | Yes, read-only, runs on your machine | Yes, hosted by Dovetail | Enterprise only (custom) | Enterprise plans only |

Prices are from each company's own pricing page and MCP details from its own
pages, checked on 11 December 2026; they may have changed since. ¹ Not mentioned
on the pricing page. If any of this is wrong, open an issue and we'll fix it.

## What it does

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

## Quick start (Docker)

You need Docker with Compose.

```sh
git clone https://github.com/launchtik/vaundro.git
cd vaundro
export SECRET_KEY=$(openssl rand -hex 32)   # needed to save AI keys in the UI; keep it
docker compose up --build
```

Open http://localhost:8000. The JSON API and its docs are at `/docs`.

To try it with six sample interviews:

```sh
docker compose exec api python -m app.demo
```

To turn on AI analysis for every workspace, also set `AI_API_KEY` (an
Anthropic key) before `docker compose up`, or paste a key per workspace under
**AI settings**. Without a key everything except AI analysis works.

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

## Hosted version

Don't want to run a server? A hosted Vaundro is planned at $19, $59 and $129
per workspace per month, still using your own AI key. The waitlist page lives
in [`site/`](site/).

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

## License

AGPL-3.0-or-later. You can self-host, modify and use Vaundro for free. If you
offer a modified version to others over a network, you must publish your
changes under the same license.

# Vaundro

**The open-source research repository. Self-host it free, keep interviews on your own server, and bring your own AI key. No AI credits.**

<!-- RAILWAY-BUTTON: restore once the repository is public and the Railway template exists
(see docs/railway-template.md); replace TEMPLATE_CODE with the template's code.
[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/new/template/TEMPLATE_CODE?utm_medium=integration&utm_source=button&utm_campaign=vaundro)
-->

Upload interview transcripts, highlight and tag the quotes that matter, search
across every interview, and ask AI questions on your own API key. Claude can
read it all through the built-in MCP server. Self-host it for free under
AGPL-3.0; a hosted version is on the way. Website: [vaundro.com](https://vaundro.com).
Try it without installing anything: [demo.vaundro.com](https://demo.vaundro.com).

<p align="center"><img src="docs/demo.gif" width="960" alt="Vaundro demo: upload a transcript, highlight and tag a quote, search across interviews, add your own AI key"></p>
<p align="center"><sub>Made-up sample interviews (<code>python -m app.demo</code>). The AI step shows where your own key goes; no AI output is shown.</sub></p>

> Status: v0.1, first release. Accounts, transcripts, highlights, tags,
> search, AI analysis, the MCP server and transcribing recordings on your own
> server work. AI runs on Anthropic, on a local model (Ollama, vLLM, LM Studio) or any
> OpenAI-compatible server, or on Azure OpenAI. Not yet: SSO, sending email. Put it behind
> HTTPS before you open it to the internet (see
> [Running it on a server](#running-it-on-a-server)).

## Why Vaundro

Research tools have moved to annual contracts, sales calls and AI credits.
Vaundro keeps your interviews on a server you control, sends them only to the
AI provider you choose with your own key, and costs nothing to run yourself.

Competitors as of December 2026:

| | **Vaundro** | Dovetail | Condens | Marvin |
|---|---|---|---|---|
| **Price** | Free to self-host. Hosted: $24 / $69 / $149 a month, flat, viewers free (planned) | No free plan (30-day trial). Bronze: $4,800/year for 5 users, plus AI credits at 15¢ each (the Bronze plan is marked "coming soon"). Silver and Gold: talk to sales | Lite: from €15/month (€165/year) for 1 contributor, €15/month per extra one. Business: from €500/month billed yearly for 5 contributors, €85/month per extra one. Enterprise: contact sales | Free plan with core features. Starter, Pro and Enterprise: no prices published |
| **Self-hosting** | Yes, one `docker compose up` | Not listed¹ | Not listed¹ (cloud in the EU or US) | Not listed¹ |
| **Your own AI key** | Yes: Anthropic, Azure OpenAI, or any OpenAI-compatible server, including a local model (Ollama, vLLM) | Not listed¹ (Gold lets you choose which models process your data) | Not listed¹ (Enterprise can connect a company LLM through a custom MCP connection) | Not listed¹ |
| **Open source** | Yes, AGPL-3.0 | No | No | No |
| **MCP server** | Yes, read-only, next to your own data | Yes, all plans, read and write; your data stays in Dovetail's cloud | Business and Enterprise, read and write | Pro and Enterprise², read and write |

For scale: Dovetail's cheapest listed plan is $4,800 a year for 5 users before
AI credits. Self-hosted Vaundro is free, and the largest planned hosted plan is
$149 a month ($1,788 a year) for up to 5 workspaces, with AI billed by your own provider.

Checked on each company's own pricing page, help centre and developer docs on
11 and 12 December 2026 (Dovetail's pricing rechecked on 13 December 2026);
prices and plans may have changed since. Pricing pages:
[Dovetail](https://dovetail.com/pricing/), [Condens](https://condens.io/pricing/),
[Marvin](https://heymarvin.com/pricing).
¹ Not mentioned on the pages we checked. ² Marvin's pricing page lists MCP on
Pro; its help centre says Enterprise only. If any of this is wrong, open
an issue and we'll fix it. A longer comparison with Dovetail, including what
Vaundro doesn't do yet: [vaundro.com/dovetail-alternative](https://vaundro.com/dovetail-alternative).
Compared with Condens and Aurelius: [vaundro.com/vs-condens-aurelius](https://vaundro.com/vs-condens-aurelius).

## What it does

- **Workspaces and projects**, one project per study.
- **Transcripts**: upload one or many `.vtt`, `.srt`, `.docx`, `.txt`, `.md`,
  `.json` or `.csv` files, or paste text. Exports from Zoom, Teams, Google
  Meet, Otter, Fireflies, Grain, Granola and Dovetail keep their speakers and
  timestamps, and the call's title and date when the file has them. Transcripts
  copied from Fathom or tl;dv can be pasted. These are file and paste imports,
  not live connections to those tools; the Fireflies, Grain and Granola layouts
  haven't been checked against real files yet
  ([docs/recorder-formats.md](docs/recorder-formats.md)).
- **Recordings transcribed on your own server** (optional, see
  [Transcribing recordings](#transcribing-recordings)): upload audio or video and
  get a transcript with timestamps and speakers. Open speech models run on the
  server's CPU, so the recording never goes to another company, and it's deleted
  once the transcript is made. Words the model wasn't sure of are marked, and any
  line can be corrected.
- **Highlights**: select any passage in a transcript, tag it, add a note.
- **Play the quote**: give an interview a link to your own copy of its recording
  (YouTube, Vimeo, Loom, a video or audio file on S3 or your NAS, Drive, Zoom...)
  and each highlight gets "Play at 12:34". YouTube, Vimeo, Loom and direct media
  files open at that moment; for other hosts the time is shown to skip to.
  Vaundro stores only the link, never the recording.
- **Tags**: workspace-wide or per project, with colours and counts.
- **Search** across transcripts and highlights, in one project or the whole
  workspace, with phrases (`"bank connection"`), exclusions (`-pricing`) and `or`.
  Filter to highlights with one tag. Search matches English word forms, not
  exact words: `pause` also finds "paused" and "pausing". Common words such as
  "not" and "too" are ignored, partial words (`invoi`) don't match, and Korean
  and other languages match whole words only.
- **Import from Dovetail**: upload the project's transcripts (`.vtt`) and its
  highlights CSV. Highlights land on their exact passage in the transcript,
  with their tags, when the transcript can be found. Unknown column names can be
  mapped by hand, and running the same import twice adds nothing new. The
  column names are a best guess until the importer meets a real Dovetail export.
- **AI analysis on your own API key** (see below): themes across a project's
  highlights, interview summaries, and questions answered with cited quotes.
- **MCP server** so Claude and other assistants can read your interviews.
- A web UI for all of the above, and a JSON API at `/api/v1` (docs at `/docs`).

## Quick start (Docker)

You need Docker with Compose.

```sh
git clone https://github.com/launchtik/vaundro.git
cd vaundro
echo "SECRET_KEY=$(openssl rand -hex 32)" > .env   # needed to save AI keys in the UI; keep this file
docker compose up --build
```

Open http://localhost:8000 and create the first account; you become the owner.
The JSON API and its docs are at `/docs`.

To try it with six sample interviews (they go into a "Demo team" workspace
that your account owns):

```sh
docker compose exec api python -m app.demo
```

Docker Compose reads `.env` on every start, so the same `SECRET_KEY` is used
each time. Other settings from the table below go in the same file.

To turn on AI analysis for every workspace, also add `AI_API_KEY=` (an
Anthropic key) to `.env` before `docker compose up`, or set it up per workspace under
**AI settings**. To use a local model instead, see
[docs/ai-providers.md](docs/ai-providers.md). Without AI set up, everything except AI analysis works.

<!-- IMAGE: restore once v0.1.0 is tagged and .github/workflows/docker-image.yml has published
it (check the package is public under the repository's Packages).
### Ready-made image

Release images for amd64 and arm64 are at `ghcr.io/launchtik/vaundro`. To use one instead
of building, replace `build: .` under `api` in `docker-compose.yml` with
`image: ghcr.io/launchtik/vaundro:0.1` and run `docker compose up -d`. For
[transcription](#transcribing-recordings), the `0.1-transcribe` image has the speech
libraries built in: use it for the `worker` service (in place of its `build:` section).
-->

<!-- RAILWAY-BUTTON: restore with the button at the top.
### One click on Railway

Press **Deploy on Railway** at the top of this page. Railway sets up Vaundro and a
Postgres database, generates `SECRET_KEY` and `SETUP_TOKEN`, and gives the app an
https address. When the deploy finishes, open that address, copy `SETUP_TOKEN` from
the Vaundro service's **Variables** tab into the setup page, and create the first
account. Railway bills your own Railway account for what the two services use.
To turn on AI for every workspace, add `AI_API_KEY` under **Variables**, or paste
a key per workspace under **AI settings**.
-->

## Running it on a server

### HTTPS

Vaundro speaks plain HTTP on port 8000. On a server, put a reverse proxy that
handles HTTPS in front of it and keep port 8000 off the internet. With
[Caddy](https://caddyserver.com) on the same machine (it gets the certificate
for you; point your domain's DNS at the server and open ports 80 and 443):

```
# /etc/caddy/Caddyfile
research.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Then add these lines to `.env` and run `docker compose up -d` again:

```sh
BIND_ADDRESS=127.0.0.1                    # publish port 8000 on localhost only
BASE_URL=https://research.example.com     # invite links, Secure cookies, same-site check
FORWARDED_ALLOW_IPS=*                     # trust Caddy's X-Forwarded-* (only localhost can reach the app now)
SETUP_TOKEN=some-long-random-value        # until you have created the first account
```

nginx, Traefik or a cloud load balancer work the same way, as long as they
pass `X-Forwarded-Proto` and `X-Forwarded-For`. Managed hosts such as Railway
already end HTTPS for you; set `BASE_URL` and `FORWARDED_ALLOW_IPS=*` there.

Postgres is not published on any host port; only the app container can reach
it.

### Backups

Everything lives in the Postgres volume. Back it up with:

```sh
docker compose exec -T db pg_dump -U app -Fc app > vaundro-$(date +%F).dump
```

Keep a copy of `.env` too, somewhere safe and separate: without the same
`SECRET_KEY`, AI keys saved in workspaces can't be decrypted after a restore
(everything else still restores; owners would paste their keys again). The
dump holds your interview transcripts, so store it encrypted. To run it
nightly, put the line above in cron (with `cd /path/to/vaundro &&` in front).

Owners can also download one workspace at a time as a zip (see
[Export](#accounts-and-access)); that is a copy for people, not a backup you
can restore.

### Restoring

Restore into an empty database, with the same or a newer Vaundro version:

```sh
# On a new machine: clone the repo and put your saved .env back first.
# On the same machine: `docker compose down -v` first. This DELETES the current database.
docker compose up -d --wait db
docker compose exec -T db pg_restore -U app -d app --no-owner < vaundro-2027-01-12.dump
docker compose up -d --build
```

The app applies any newer database migrations when it starts.

### Upgrading

```sh
docker compose exec -T db pg_dump -U app -Fc app > before-upgrade.dump
git pull
docker compose up -d --build
docker compose logs api        # check it started without errors
```

Migrations run automatically on start and only move forward. To go back to an
older version, restore the dump you made before upgrading.

## Accounts and access

- **First run**: the first visit opens `/setup`, where you create the first
  account. Set `SETUP_TOKEN` if the server is reachable by others before you
  get there; `/setup` then asks for it.
- **Your team**: on a workspace's **Members** page, an owner invites people by
  email or with an open link. People who already have an account are added
  straight away; others get a link that works once and expires in 14 days.
  Vaundro does not send email, so you send the link yourself.
- **Roles** (per workspace): *owners* manage members and the AI key, *editors*
  add and change research, *viewers* read and search. People only ever see the
  workspaces they belong to.
- **Sign-up** is by invite only. Set `ALLOW_SIGNUP=true` to let anyone create
  an account (they start with no workspaces).
- **Passwords** are hashed with Argon2id. A login ends after 2 hours without
  any activity (`SESSION_IDLE_MINUTES`), and 30 days after signing in at the
  latest (`SESSION_DAYS`). Session cookies are HttpOnly and SameSite=Lax, and
  Secure when the site is served over HTTPS. Changing your password
  logs out your other devices. Ten wrong passwords in 15 minutes for one
  email, or from one IP address, lock it out for 15 minutes ("Too many failed
  attempts"). The counter lives in the app process, so a restart clears it.
- **Activity log**: owners see it from the workspace or **Members** page (and
  at `GET /api/v1/workspaces/{id}/audit`). It records members' sign-ins,
  failed and blocked ones included, password changes and API tokens, plus
  workspace changes: invites, members added, removed or given a new role, AI
  key changes, workspace exports, deleted accounts and workspaces, and deleted
  projects, transcripts, highlights and tags. Each
  entry has who, when (UTC) and the IP address; secrets are never stored. The
  database refuses to edit entries and keeps them for at least a year.
  `vaundro audit` shows the whole server's log.
- **Transcript access log**: owners also see who opened each transcript's full
  text, on the web page, through the API (`GET .../transcripts/{id}`), the MCP
  server's `get_transcript`, or in an export (**Transcript access** on the
  workspace page, `GET /api/v1/workspaces/{id}/access-log`). Search results and
  highlight lists are not counted. Kept like the activity log: at least a year,
  also after the transcript is deleted. `vaundro prune-logs` deletes entries
  of both logs once they are more than a year old (run it from cron if you like).
- **Export**: an owner can download the whole workspace as a zip under
  **Settings, export and delete** (or `GET /api/v1/workspaces/{id}/export`):
  transcripts as text and JSON (with timings), highlights and tags as CSV and
  JSON, saved AI results, members and roles. Saved AI keys are never exported.
- **Deleting**: an owner can delete a workspace on the same page (type its
  short name to confirm; or `DELETE /api/v1/workspaces/{id}?confirm=SLUG` with
  a write token). Everything in it goes at once. Anyone can delete their own
  account under **Account** with their password. Workspaces where they are the
  only member go with it; if they are the only owner of a workspace other
  people use, they must hand over ownership or delete it first.
- **API tokens**: create them under **Account** (read or write) and send
  `Authorization: Bearer vd_...`. A token sees the workspaces its owner sees.
- **Admin commands** for whoever runs the server:

```sh
docker compose exec api vaundro reset-password you@example.com
docker compose exec api vaundro create-user someone@example.com
docker compose exec api vaundro add-member WORKSPACE_SLUG someone@example.com --role editor
docker compose exec api vaundro create-token you@example.com --scope read
docker compose exec api vaundro list-users
docker compose exec api vaundro audit --workspace WORKSPACE_SLUG
docker compose exec api vaundro prune-logs          # drop log entries older than a year
```

| Variable | Default | Meaning |
|---|---|---|
| `SETUP_TOKEN` | none | If set, `/setup` asks for it before creating the first account |
| `ALLOW_SIGNUP` | `false` | Let anyone sign up without an invite |
| `BASE_URL` | from the request | Public address, e.g. `https://research.example.com`, used in invite links and the cross-site check behind a proxy |
| `COOKIE_SECURE` | auto | Force the Secure cookie flag on or off (auto: on for https) |
| `SESSION_DAYS` | `30` | Longest a login lasts, counted from signing in |
| `SESSION_IDLE_MINUTES` | `120` | Sign out after this long without any request (`0` = never) |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Proxies whose `X-Forwarded-Proto`/`X-Forwarded-For` are trusted (read by uvicorn) |
| `BIND_ADDRESS` | `0.0.0.0` | Docker Compose only: the host address port 8000 is published on (`127.0.0.1` behind a proxy on the same machine) |

Behind a reverse proxy that ends HTTPS (Caddy, nginx, Railway, a Hetzner load
balancer), set `BASE_URL` to the https address so cookies get the Secure flag
and form posts pass the same-site check, and set `FORWARDED_ALLOW_IPS` to the
proxy's address (or `*` if only the proxy can reach the container) so the
activity log records visitors' IP addresses instead of the proxy's and pages
send `Strict-Transport-Security`.

**Hosting on Railway?** Railway's audit log (who opened the server or database
from the dashboard, deploys, variable changes) keeps entries only 48 hours on
Trial/Hobby and 30 days on Pro. Set `RAILWAY_AUDIT_TOKEN` to a Railway
workspace token and Vaundro copies them every 6 hours
(`RAILWAY_AUDIT_INTERVAL_MINUTES`) into an append-only table kept at least a
year. It reads only the project it runs in (`RAILWAY_PROJECT_ID`, set by
Railway) plus workspace-level entries; `RAILWAY_AUDIT_PROJECT_ID=all` reads
every project. Check it with `vaundro railway-audit status`, `list`, or
`GET /healthz/railway-audit`.

## Transcribing recordings

Upload an audio or video recording on a project page and get a transcript with
timestamps and speakers. Open speech models run on your server's CPU (no GPU, no
PyTorch), so the recording never goes to another company. It is kept in the
database only until its transcript is made, then deleted.

Off by default, because it needs a few GB of memory and uses the CPU hard while it
works. To turn it on with Docker:

```sh
echo "TRANSCRIBE=worker" >> .env
docker compose --profile transcribe up -d --build
```

This starts a second container, `worker`, that takes uploaded recordings from the
database one at a time, so the web app stays responsive. The first recording
downloads the speech models (about 1 GB) into the `models` volume; to fetch them
in advance, run
`docker compose --profile transcribe run --rm worker vaundro transcribe download`.
A **Transcribe a recording** box then appears on every project page. Without
Docker, `pip install ".[transcribe]"` and run `vaundro transcribe worker` next to
the app; `TRANSCRIBE=app` runs the work inside the web app instead, which is fine
for a small team but slows the pages while a recording is transcribed. Railway
setup is in [docs/transcription.md](docs/transcription.md#railway).

Pick the model with `TRANSCRIBE_MODEL`:

| Model | Languages | Speed (4 CPU threads) | Memory while working | Words wrong in the quality check |
|---|---|---|---|---|
| `whisper-turbo` (default, Whisper large-v3-turbo) | 99, including Korean, Japanese, Chinese | about 25 min of CPU per hour of audio | about 2.5 GB | 1.0% |
| `parakeet-v3` (NVIDIA Parakeet TDT 0.6B v3) | English and 24 other European languages | about 9 min per hour | about 1.6 GB | 1.6% |

With the default 2 threads expect roughly 1.7 times as long. Memory grows by about
4 MB per minute of recording. Parakeet also marks each word it was unsure of;
with either model, stretches that look wrong (repeats, too few or too many words
for the speech) are shaded, and a **Correct** page fixes lines and renames
speakers while highlights stay on their words.

Speakers are told apart with pyannote segmentation 3.0 and NVIDIA TitaNet voice
fingerprints. Every model file comes from the sherpa-onnx project's GitHub
releases and is checked against a pinned SHA-256, so no Hugging Face account or
token is needed. Licences (MIT and CC-BY-4.0) are listed in
[docs/transcription.md](docs/transcription.md#models-and-their-licences).

**Limits.** The quality check in CI (12 recordings; a build fails above 3% of
words wrong or below 95% of speech under the right speaker) uses English only,
and its interviews are synthetic voices, which are cleaner than real calls.
Expect more mistakes with crosstalk, accents, names and jargon, and check marked
lines before you quote them. Other languages, including Korean, have not been
measured. Recordings over 120 minutes or 500 MB are refused by default
(`TRANSCRIBE_MAX_MINUTES`, `TRANSCRIBE_MAX_UPLOAD_MB`). Of the ready-made images,
only the `-transcribe` one can transcribe. The public demo doesn't take uploads.

## AI analysis

Vaundro calls the AI provider you choose, with **your** key; nothing goes through us.

- **Anthropic** (default model `claude-opus-5-5`).
- **A local model or any OpenAI-compatible server**: Ollama, vLLM, LM Studio,
  llama.cpp, LiteLLM, or hosted ones such as OpenAI or OpenRouter. With a model
  on your own machine and transcription on your own server, no interview text
  leaves your network.
- **Azure OpenAI**, with your resource's deployment.
- AWS Bedrock, Google Vertex AI and others through a LiteLLM proxy.

Setup for each, including Ollama in Docker: [docs/ai-providers.md](docs/ai-providers.md).

- **Themes**: groups a project's highlights into themes. Save a theme as a tag
  in one click.
- **Summary**: a short summary of one interview with key points, each backed by
  a quote you can jump to or save as a highlight.
- **Ask**: a question across a project's interviews, answered with numbered
  citations to the exact passages.

Quotes are checked against the transcript; one the model got wrong is shown
with a warning instead of being linked. An answer in the wrong shape (more common
with small local models) is an error, and nothing is saved. Transcript text is
sent to the model as data, never as instructions.

Set it up either way:

1. **Per workspace**: open the workspace page, **AI settings**, choose the
   provider and paste a key (or, for a local server, its address and model).
   Keys are encrypted at rest with `SECRET_KEY` (required for this), never shown
   again (only the last four characters) and never logged. Changing the server
   removes the saved key, so a key is never sent somewhere new.
2. **Server-wide**: environment variables below. A workspace's own settings win,
   and the server's key is never sent to a server a workspace chose.

| Variable | Default | Meaning |
|---|---|---|
| `SECRET_KEY` | none | Encrypts saved workspace keys. Set a long random value and keep it. |
| `AI_PROVIDER` | `anthropic` | `anthropic`, `openai` (any OpenAI-compatible server), `azure`, or `fake` for offline demos and tests |
| `AI_API_KEY` | none | Server-wide key (falls back to `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `AZURE_OPENAI_API_KEY`) |
| `AI_MODEL` | `claude-opus-5-5` | Model id (Azure: the deployment name). Required for `openai` and `azure` |
| `AI_BASE_URL` | none | `openai`: server address, e.g. `http://localhost:11434/v1`; `azure`: resource endpoint |
| `AI_API_VERSION` | none | `azure` only, for the older deployment URLs |
| `AI_TIMEOUT_SECONDS` | `600` | How long to wait for one answer from an `openai` or `azure` server |
| `AI_ALLOW_PRIVATE_URLS` | on when self-hosted | Whether workspaces may use private or local AI addresses (off when `HOSTED=true`) |
| `AI_EFFORT` | `medium` | `anthropic` only: `low`, `medium`, `high`, `xhigh` or `max` |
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

It acts as one account: create a **read** API token under **Account** and
give it to the server as `VAUNDRO_TOKEN`. The assistant then sees exactly the
workspaces that account sees.

**Claude Code**, with Vaundro running in Docker:

```sh
claude mcp add vaundro -- docker compose -f /path/to/vaundro/docker-compose.yml exec -T -e VAUNDRO_TOKEN=vd_... api python -m app.mcp_server
```

**Claude Desktop**: add this to `claude_desktop_config.json` (Settings,
Developer, Edit config) and restart Claude:

```json
{
  "mcpServers": {
    "vaundro": {
      "command": "docker",
      "args": ["compose", "-f", "/path/to/vaundro/docker-compose.yml", "exec", "-T",
               "-e", "VAUNDRO_TOKEN=vd_...", "api", "python", "-m", "app.mcp_server"]
    }
  }
}
```

Without Docker, point the command at your virtualenv instead, for example
`/path/to/vaundro/.venv/bin/vaundro-mcp` with `DATABASE_URL` and
`VAUNDRO_TOKEN` set in `env`.

To serve it over HTTP instead (`http://localhost:8001/mcp`), run
`python -m app.mcp_server --http --port 8001`. Each client then sends its own
token as `Authorization: Bearer vd_...`; requests without a valid token get 401.

Then ask things like *"What did people in the invoicing study say about bank
connections? Quote them."*

## Importing from Dovetail

Dovetail has no full export, but each project can export its highlights as a
CSV and its transcripts as `.vtt` files.

1. In Vaundro, create a project and upload the `.vtt` files.
2. Use **Import from Dovetail** on the project page with the highlights CSV.
   Leave **Preview first** on to see what will happen before anything is saved,
   then press **Import** on the preview page.
3. If the preview cannot find the highlight text column, type the column names
   from your file into the mapping fields and try again.

A highlight is placed in a transcript when the CSV row names that transcript
(matching its title or file name) or when its quote appears in exactly one
transcript. Others are kept as unlinked highlights with their source noted.

## Running a public demo

`DEMO_MODE=true` turns an instance into a try-it-now demo. Run it as its own
instance with its own empty database, never on one with real data.

- The log-in page becomes a "Start the demo" button. Each visitor gets a
  throwaway account (no email, no password) with a fresh copy of the sample
  workspace in `examples/demo-workspace/`, so nobody sees anybody else's edits.
- Each copy is deleted `DEMO_TTL_HOURS` after it was made.
- Visitors can highlight, tag, note, search, delete and export. Uploading or
  pasting transcripts, imports, invites, API tokens, passwords and AI keys are off,
  and the JSON API only reads.
- AI shows results prepared in `project.json` and never calls a model, so no API
  key is needed or used, even if the server has one.
- No IP addresses go into the activity and access logs.

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_MODE` | `false` | Turn the demo on |
| `DEMO_TTL_HOURS` | `24` | How long a visitor's copy lasts |
| `DEMO_STARTS_PER_HOUR` | `5` | New demos per IP address per hour (needs `FORWARDED_ALLOW_IPS` behind a proxy) |
| `DEMO_MAX_ACTIVE` | `500` | Refuse new demos above this many live copies |

## Hosted version

Don't want to run a server? A hosted Vaundro is planned at $24, $69 and $149
a month: one flat price per plan, never per seat, with viewers free on every
plan, still using your own AI key.
Join the waitlist at [vaundro.com](https://vaundro.com#waitlist); the page's
source lives in [`site/`](site/).

The plan and billing code for that service is in this repository and switched
off unless `HOSTED=true`; see [docs/hosted.md](docs/hosted.md).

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

## Contributing and security

Bug reports, importer fixes and small pull requests are welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems privately,
as [SECURITY.md](SECURITY.md) describes; it also lists what Vaundro sends off
your server and when. Release notes are in [CHANGELOG.md](CHANGELOG.md).

## License

AGPL-3.0-or-later. You can self-host, modify and use Vaundro for free. If you
offer a modified version to others over a network, you must publish your
changes under the same license.

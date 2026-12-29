# Vaundro

**The open-source user research repository, and a self-hosted Dovetail alternative. Self-host it free, keep interviews on your own server, and bring your own AI key. No AI credits.**

<!-- release:if railway_template | railway_template=vaundro
[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/new/template/{{railway_template}}?utm_medium=integration&utm_source=button&utm_campaign=vaundro)
release:then -->
[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/new/template/vaundro?utm_medium=integration&utm_source=button&utm_campaign=vaundro)
<!-- release:end -->

Upload interview transcripts, highlight and tag the quotes that matter, search
across every interview, and ask AI questions on your own API key. Claude can
read it all through the built-in MCP server. Self-host it for free under
AGPL-3.0, or use the hosted service at [app.vaundro.com](https://app.vaundro.com). Website: [vaundro.com](https://vaundro.com).
Try it without installing anything: [demo.vaundro.com](https://demo.vaundro.com).

<p align="center"><img src="docs/demo.gif" width="960" alt="Vaundro demo: upload a transcript, highlight and tag a quote, search across interviews, add your own AI key"></p>
<p align="center"><sub>Made-up sample interviews (<code>python -m app.demo</code>). The AI step shows where your own key goes; no AI output is shown.</sub></p>

<!-- release:if not released (off)
> Status: v0.1, not released yet. Accounts, transcripts, highlights, tags,
> search, AI analysis, the MCP server and transcribing recordings on your own
> server work. AI runs on Anthropic, on a local model (Ollama, vLLM, LM Studio) or any
> OpenAI-compatible server, or on Azure OpenAI. Not yet: SSO, sending email. Put it behind
> HTTPS before you open it to the internet (see
> [Running it on a server](#running-it-on-a-server)).
release:end -->
<!-- release:if released -->
> Status: v1.0. Accounts, transcripts, highlights, tags,
> search, AI analysis, the MCP server and transcribing recordings on your own
> server work. AI runs on Anthropic, on a local model (Ollama, vLLM, LM Studio) or any
> OpenAI-compatible server, or on Azure OpenAI. Not yet: SSO, sending email. Put it behind
> HTTPS before you open it to the internet (see
> [Running it on a server](#running-it-on-a-server)).
<!-- release:end -->

## Why Vaundro

Research tools have moved to annual contracts, sales calls and AI credits.
Vaundro keeps your interviews on a server you control, sends them only to the
AI provider you choose with your own key, and costs nothing to run yourself.

Competitors as of December 2026:

| | **Vaundro** | Dovetail | Condens | Marvin |
|---|---|---|---|---|
| **Price** | Free to self-host. Hosted: $29 / $89 / $199 a month or $290 / $890 / $1,990 a year, flat, viewers free, 14-day free trial (launch price $19 / $59 / $149 a month for the first 12 months, or $190 / $590 / $1,490 for the first year) | No free plan (30-day trial). Bronze: $4,800/year for 5 users, plus AI credits at 15¢ each (the Bronze plan is marked "coming soon"). Silver and Gold: talk to sales | Lite: from €15/month (€165/year) for 1 contributor, €15/month per extra one. Business: from €500/month billed yearly for 5 contributors, €85/month per extra one. Enterprise: contact sales | Free plan with core features. Starter, Pro and Enterprise: no prices published |
| **Self-hosting** | Yes, one `docker compose up` | Not listed¹ | Not listed¹ (cloud in the EU or US) | Not listed¹ |
| **Your own AI key** | Yes: Anthropic, Azure OpenAI, or any OpenAI-compatible server, including a local model (Ollama, vLLM) | Not listed¹ (Gold lets you choose which models process your data) | Not listed¹ (Enterprise can connect a company LLM through a custom MCP connection) | Not listed¹ |
| **Open source** | Yes, AGPL-3.0 | No | No | No |
| **MCP server** | Yes, read-only, next to your own data | Yes, all plans, read and write; your data stays in Dovetail's cloud | Business and Enterprise, read and write | Pro and Enterprise², read and write |

For scale: Dovetail's cheapest listed plan is $4,800 a year for 5 users before
AI credits. Self-hosted Vaundro is free, and the largest hosted plan is
$1,990 a year ($199 a month) for up to 5 workspaces, with AI billed by your own provider.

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
Compared with Marvin: [vaundro.com/vs-marvin](https://vaundro.com/vs-marvin).

## What it does

- **Workspaces and projects**, one project per study.
- **Transcripts**: upload one or many `.vtt`, `.srt`, `.docx`, `.txt`, `.md`,
  `.json` or `.csv` files, or paste text. Exports from Zoom, Teams, Google
  Meet, Otter, Fireflies, Grain, Granola, Tactiq and Dovetail keep their speakers and
  timestamps, and the call's title and date when the file has them. Paste copied
  transcripts from Fathom or tl;dv, or upload them as text. You can also upload a saved
  Fathom transcript JSON response. See the supported layouts and verification status
  in [docs/recorder-formats.md](docs/recorder-formats.md).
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
each time. Every other setting goes in the same file
([docs/configuration.md](docs/configuration.md)); the full guide, with HTTPS and
installing without Docker, is [docs/installation.md](docs/installation.md).

To turn on AI analysis for every workspace, also add `AI_API_KEY=` (an
Anthropic key) to `.env` before `docker compose up`, or set it up per workspace under
**AI settings**. To use a local model instead, see
[docs/local-ai.md](docs/local-ai.md). Without AI set up, everything except AI analysis works.

<!-- release:if image_public -->
### Ready-made image

Release images for amd64 and arm64 are at `ghcr.io/launchtik/vaundro`. To use one instead
of building, replace `build: .` under `api` in `docker-compose.yml` with
`image: ghcr.io/launchtik/vaundro:1.0` and run `docker compose up -d`. For
[transcription](#transcribing-recordings), the `1.0-transcribe` image has the speech
libraries built in: use it for the `worker` service (in place of its `build:` section).
<!-- release:end -->

<!-- release:if railway_template -->
### One click on Railway

Press **Deploy on Railway** at the top of this page. Railway sets up Vaundro and a
Postgres database, generates `SECRET_KEY` and `SETUP_TOKEN`, and gives the app an
https address. When the deploy finishes, open that address, copy `SETUP_TOKEN` from
the Vaundro service's **Variables** tab into the setup page, and create the first
account. Railway bills your own Railway account for what the two services use.
To turn on AI for every workspace, add `AI_API_KEY` under **Variables**, or paste
a key per workspace under **AI settings**. Transcription and updates on Railway:
[docs/installation.md](docs/installation.md#deploy-on-railway).
<!-- release:end -->

## Running it on a server

Before you open Vaundro to the internet, put it behind HTTPS and keep port 8000
closed. Then set up backups, and know how to update:

- [Installation](docs/installation.md#put-it-on-a-server-with-https): HTTPS with
  Caddy, nginx or a cloud host; `BASE_URL` and `FORWARDED_ALLOW_IPS`
- [Backups and restoring](docs/backups.md): a nightly `pg_dump`, and keeping
  `SECRET_KEY` safe
- [Alerts by email](docs/alerts.md): when the site is down, errors pile up or a
  backup stops
- [Updating](docs/updating.md): back up, `git pull`, rebuild; migrations run on start

## Accounts and access

- **First run**: the first visit opens `/setup`, where you create the first
  account. Set `SETUP_TOKEN` if the server is reachable by others before you
  get there; `/setup` then asks for it.
- **Your team**: on a workspace's **Members** page, an owner invites people by
  email or with an open link. People who already have an account are added
  straight away (with open sign-up, once their address has been checked); others get a
  link that works once and expires in 14 days.
  Vaundro doesn't email invites, so you send the link yourself.
- **Roles** (per workspace): *owners* manage members and the AI key, *editors*
  add and change research, *viewers* read and search. People only ever see the
  workspaces they belong to.
- **Sign-up** is by invite only. Set `ALLOW_SIGNUP=true` to let anyone create
  an account (they start with no workspaces).
- **Passwords** are hashed with Argon2id. A login ends after 2 hours without
  any activity (`SESSION_IDLE_MINUTES`), and 30 days after signing in at the
  latest (`SESSION_DAYS`). Session cookies are HttpOnly and SameSite=Lax, and
  Secure when the site is served over HTTPS. **Account** lists the devices
  you're logged in on (browser, system, last activity), and you can log out
  any one of them or all the others. Changing your password
  logs out your other devices. **Two-factor sign-in** (Account page) adds a
  code from an authenticator app at log-in, with ten single-use recovery codes
  for a lost phone. It needs `SECRET_KEY` (the app secret is stored encrypted
  with it). API tokens and the MCP server are not affected. If someone loses
  both, the server admin turns it off with `vaundro reset-2fa EMAIL`. A workspace
  owner can **require two-factor sign-in** for everyone in the workspace, and list
  the **email domains** that may join (Workspace settings, Sign-in rules). A member
  without two-factor sign-in stays a member but can't open the workspace, in the
  browser, the API or MCP, until they turn it on. Ten wrong passwords in 15 minutes for one
  email, or from one IP address, lock it out for 15 minutes ("Too many failed
  attempts"). The counter lives in the app process, so a restart clears it.
  One address can make at most 20 new accounts an hour. Pages send a Content
  Security Policy that allows scripts only from the app itself, and changing
  your password makes any reset link already emailed stop working.
- **Email**: a self-hosted server sends none until you set up an SMTP
  service ([docs/email.md](docs/email.md)). Then it sends password reset
  links and an address check for open sign-ups. The hosted service sends
  these, plus billing notices, through Resend. Once email works, people can
  also get comment notifications and a workspace's research digest
  ([docs/notifications.md](docs/notifications.md)); these leave out comment
  text and interview quotes unless an owner allows them. No newsletters.
  Without email, reset passwords with `vaundro reset-password`.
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
  JSON, reports, decision notes, comments, saved searches, saved AI results,
  members and roles. Saved AI keys, passwords and tokens are never exported.
  Another Vaundro can import the zip into an empty workspace
  ([docs/export-import.md](docs/export-import.md)).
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

The account settings (`SETUP_TOKEN`, `ALLOW_SIGNUP`,
`BASE_URL`, `SESSION_DAYS`, `SESSION_IDLE_MINUTES`, `FORWARDED_ALLOW_IPS`) are in
[docs/configuration.md](docs/configuration.md#accounts-and-sign-in). Behind a
proxy, set `BASE_URL` and `FORWARDED_ALLOW_IPS` as
[docs/installation.md](docs/installation.md#put-it-on-a-server-with-https) shows.
On Railway, Vaundro can keep a copy of Railway's own audit log for a year:
see [docs/backups.md](docs/backups.md#railway).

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

Setup for each: [docs/ai-providers.md](docs/ai-providers.md) for hosted APIs,
[docs/local-ai.md](docs/local-ai.md) for Ollama and other local servers.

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
2. **Server-wide**: environment variables in `.env`. A workspace's own settings win,
   and the server's key is never sent to a server a workspace chose.

Every AI setting is in [docs/configuration.md](docs/configuration.md#ai).

For the Opus and Sonnet 5 family models, requests the model declines are
retried once on a fallback model chosen by Anthropic (server-side fallback).
Each run costs what your provider charges for its tokens; results are saved,
so viewing them again is free.

## Use your interviews from Claude (MCP)

Vaundro includes a read-only [MCP](https://modelcontextprotocol.io) server, so an
assistant such as Claude Code or Claude Desktop can search your interviews and
quote them: `list_projects`, `list_transcripts`, `search`, `get_transcript`,
`list_tags` and `get_highlights`. It acts as one account through a read API
token, sees only that account's workspaces, and never changes data. Setup for
Claude Code, Claude Desktop and HTTP: [docs/mcp.md](docs/mcp.md).

Then ask things like *"What did people in the invoicing study say about bank
connections? Quote them."*

It's listed in the [official MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.launchtik/vaundro)
and on Glama, where you can browse its tools and check its quality score:

[![launchtik/vaundro MCP server](https://glama.ai/mcp/servers/launchtik/vaundro/badges/score.svg)](https://glama.ai/mcp/servers/launchtik/vaundro)

## Importing from Dovetail

Dovetail has no full export, but each project can export its transcripts as
`.vtt` files and its highlights as a CSV. Upload the `.vtt` files, then use
**Import from Dovetail** with the CSV; a preview shows what will happen before
anything is saved. Steps, and files from Zoom, Teams, Otter, Fathom and other
recorders: [docs/imports.md](docs/imports.md).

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

- New demos are limited per visitor address per hour and for everyone together per
  minute. The per-visitor limit needs the visitor's real address: on Railway the app
  reads `X-Real-IP` by itself; behind another proxy that overwrites a
  client-address header, name it in `CLIENT_IP_HEADER`, because
  `FORWARDED_ALLOW_IPS=*` alone trusts an address the visitor can write.

Its settings (`DEMO_MODE`, `DEMO_TTL_HOURS`, `DEMO_STARTS_PER_HOUR`,
`DEMO_STARTS_PER_MINUTE`, `DEMO_MAX_ACTIVE`, `CLIENT_IP_HEADER`) are in
[docs/configuration.md](docs/configuration.md#public-demo).

## Hosted version

Don't want to run a server? Hosted Vaundro opened on 20 December 2026, at
$29, $89 and $199 a month, or $290, $890 and $1,990 a year, with a 14-day free
trial at [app.vaundro.com](https://app.vaundro.com/signup). Founding customers
pay a launch price of $19, $59 and $149 a month for their first 12 months, or
$190, $590 and $1,490 for the first year on a yearly plan. One flat price per
plan, never per seat, with viewers free on every plan, still using your own AI
key. Business starts by email.
See the plans at [vaundro.com](https://vaundro.com#pricing); the page's
source lives in [`site/`](site/).

The plan and billing code for that service is in this repository and switched
off unless `HOSTED=true`; see [docs/hosted.md](docs/hosted.md).

## Documentation

Everything about running Vaundro is in [docs/](docs/README.md): installation,
configuration, updating, backups, local and external AI, transcription, imports,
MCP, the API and troubleshooting. How Vaundro protects your data, and what leaves
your server when, is on [vaundro.com/security](https://vaundro.com/security) and
[vaundro.com/data](https://vaundro.com/data).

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

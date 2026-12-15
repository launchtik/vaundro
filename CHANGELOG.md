# Changelog

What changed in each Vaundro release, newest first. Upgrading is described in
[docs/updating.md](docs/updating.md); migrations run on start.

## Unreleased

### AI

- AI on a model of your choice: besides Anthropic, any OpenAI-compatible server
  (Ollama, vLLM, LM Studio, llama.cpp, LiteLLM, OpenAI, OpenRouter …) and Azure
  OpenAI, per workspace or server-wide. With a local model and transcription on
  your own server, no interview text leaves your network. AWS Bedrock and Google
  Vertex AI work through a LiteLLM proxy. See
  [docs/ai-providers.md](docs/ai-providers.md).
- Stricter with weaker models: an answer in the wrong shape is an error and
  nothing is saved; a quote cited under the wrong passage is still found; answers
  and summaries say how many quotes weren't found in the transcripts; themes that
  point at no highlight are left out.
- Changing a workspace's AI provider or server removes its saved key unless a
  new one is entered, so a key is never sent somewhere new.

### Fixes from an outside review

- Notices at the top of a page (like "Saved.") are shown only when this
  server made them. Before, anyone could write any text into a link's
  `?msg=` and the page showed it as if it came from Vaundro.
- Phones: the interview page switches between the transcript and the
  highlights instead of stacking them, the top bar is shorter, page titles
  are smaller, and the AI analysis page no longer scrolls sideways.
- The tag box that opens after selecting text stays beside the selection
  (above it when there's no room below) and moves with the transcript.
- Demo: prepared questions are buttons, other wordings of them work, an
  unsupported question suggests the closest prepared ones, and the prepared
  answers and themes were checked against the interviews so they count
  people, not quotes. A short "Start here" guide lists four things to try.

### Layout

- The workspace menu moved to a sidebar on the left: the workspace, its
  projects (by name, the open one marked), Members and, for owners, the Admin
  pages. It can be folded to a narrow strip, and this browser remembers that.
  On phones and narrow windows it slides in from the left with a Menu button.
- Deleting asks in a Vaundro box, not the browser's own. Tag suggestions,
  date fields (a small calendar with a mouse; phones keep their own picker)
  and tag colours (ten swatches and Default) match the rest of the app.
- Edit tags saves every row with one Save tags button and warns before you
  leave with changes not saved.
- Long lists show 100 at a time with Show more; a project with many tags
  shows the first ten and a More tags list. The Start here guide sits in the
  page instead of floating over it.
- Phones: activity and access logs as stacked entries, one search box on the
  search page, and a wider reading column.

### Interviews

- Recording links: an interview can link to the team's own copy of its
  recording, and highlights and AI quotes show "Play at 12:34". YouTube,
  Vimeo, Loom and direct media file links open at that moment; other hosts
  open the recording with the time shown. Only http and https links are
  accepted. The link is in the API (`recording_url` on transcripts,
  `recording_link` on highlights), the MCP tools and the workspace export.
  Vaundro stores only the link. Migration 0011.

### Running it

- Docker Compose now passes every setting in `.env` to the app and the
  transcription worker. Before, only the settings named in
  `docker-compose.yml` reached them, so `.env` lines such as `SESSION_DAYS`,
  `AI_EFFORT` or `AI_MAX_INPUT_CHARS` were ignored. Needs Docker Compose 2.24
  or newer.
- Launch counts for the public demo, off by default and never on in a self-hosted
  install: daily totals of a few actions, no text and nothing about the visitor
  ([docs/analytics.md](docs/analytics.md)).
- `release.toml` and `scripts/release.py`: everything that may only appear once the
  repository is public is switched from one file.
- Documentation in `docs/`: installation, configuration (every setting),
  updating, backups, local AI, imports, MCP, the API and troubleshooting.
- Security policy: reports to security@vaundro.com with a reply within 7 days,
  supported versions, and `/.well-known/security.txt` on vaundro.com.

<!-- release:if not released -->
## 0.1.0 (not yet released)
<!-- release:end -->
<!-- release:if released (off)
## 0.1.0 ({{release_date}})
release:end -->

The first public release.

### Interviews

- Workspaces and projects, one project per study.
- Upload one or many transcripts (`.vtt`, `.srt`, `.docx`, `.txt`, `.md`,
  `.json`, `.csv`) or paste text. Exports from Zoom, Teams, Google Meet,
  Otter, Fireflies, Grain, Granola and Dovetail keep speakers, timestamps,
  and the call's title and date when the file has them. Fathom and tl;dv
  transcripts can be pasted. The Fireflies, Grain and Granola layouts were built
  from documentation and not yet checked against real exports
  ([docs/recorder-formats.md](docs/recorder-formats.md)).
- Highlights on any passage, with tags and notes; workspace and project tags
  with colours and counts.
- Search across transcripts and highlights, with phrases, exclusions and `or`.
  It matches English word forms ("pause" finds "paused") and ignores common
  words such as "not".
- Dovetail import from its transcripts (`.vtt`) and highlights CSV, with
  column mapping, highlights placed on their passage where the transcript is
  known, and no duplicates on a second run. Column names are a best guess until
  it meets a real Dovetail export.
- Optional transcription of audio and video on your own server (Whisper
  large-v3-turbo or Parakeet v3, on the CPU, no GPU), with speakers told apart,
  marks on words to check, and a page to correct lines and rename speakers
  while highlights stay on their words. The recording is deleted once the
  transcript is made. Off by default; runs as a separate worker
  (`TRANSCRIBE=worker`, Compose profile `transcribe`). Also in the JSON API
  (`/api/v1/projects/{id}/recordings`). A quality check on 12 reference
  recordings runs in CI. The worker frees the model's memory after 5 idle
  minutes. See [docs/transcription.md](docs/transcription.md).

### AI and Claude

- Themes, interview summaries and answers with cited quotes, on your own
  Anthropic key. Every quote is checked against the transcript.
- A read-only MCP server so Claude and other assistants can search and quote
  your interviews.

### Accounts and data

- Email and password accounts, owner / editor / viewer roles, invite links,
  read or write API tokens, and `vaundro` admin commands on the server.
- Activity log and a log of who opened each transcript, both append-only and
  kept at least a year. On Railway, the platform's own audit log can be copied
  in too (`RAILWAY_AUDIT_TOKEN`).
- Export a whole workspace as a zip; delete a workspace or your own account.
- Idle sign-out.

### Running it

- Docker Compose setup; migrations run on start.
- Ready-made images for amd64 and arm64 at `ghcr.io/launchtik/vaundro`,
  published when a release is tagged, after the tests pass: a basic image
  (`0.1`) and one with transcription built in (`0.1-transcribe`). Speech models
  download on first use.
- Public demo mode (`DEMO_MODE=true`).
- Hosted plans ($29 / $89 / $199 a month or $290 / $890 / $1,990 a year, a
  launch price of $19 / $59 / $149 a month for founding customers' first 12
  months or $190 / $590 / $1,490 for their first year on a yearly plan, and a
  14-day free trial) and Polar billing code, off unless
  `HOSTED=true`. Plans count editors only; viewers are free on every plan.

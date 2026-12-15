# Changelog

What changed in each Vaundro release, newest first. Upgrading is described in
[docs/updating.md](docs/updating.md); migrations run on start.

<!-- release:if not released (off)
## 0.1.0 (not yet released)
release:end -->
<!-- release:if released | release_date=2026-12-15
## 0.1.0 ({{release_date}})
release:then -->
## 0.1.0 (2026-12-15)
<!-- release:end -->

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
- Highlights on any passage, with tags and notes, or by typing the words
  (Previous and Next move between matches); workspace and project tags with
  colours and counts.
- Search across transcripts and highlights, with phrases, exclusions and `or`.
  It matches English word forms ("pause" finds "paused") and ignores common
  words such as "not".
- Dovetail import from its transcripts (`.vtt`) and highlights CSV, with
  column mapping, highlights placed on their passage where the transcript is
  known, and no duplicates on a second run. Column names are a best guess until
  it meets a real Dovetail export.
- Recording links: an interview can link to the team's own copy of its
  recording, and highlights and AI quotes show "Play at 12:34". YouTube,
  Vimeo, Loom and direct media file links open at that moment; other hosts
  open the recording with the time shown. Vaundro stores only the link.
- Optional transcription of audio and video on your own server (Whisper
  large-v3-turbo or Parakeet v3, on the CPU, no GPU), with speakers told apart,
  marks on words to check, and a page to correct lines and rename speakers
  while highlights stay on their words. Giving the number of speakers on
  upload (1 to 10) gives exactly that many; without it, the right number came
  out in 88% of our real-voice test recordings and never more than one off on
  clean or noisy copies. The recording is deleted once the transcript is made. Off by default; runs as a separate worker
  (`TRANSCRIBE=worker`, Compose profile `transcribe`). Also in the JSON API
  (`/api/v1/projects/{id}/recordings`). A quality check on 12 reference
  recordings runs in CI. The worker frees the model's memory after 5 idle
  minutes. See [docs/transcription.md](docs/transcription.md).

### AI and Claude

- Themes, interview summaries and answers with cited quotes, on a model of
  your choice. Every quote is checked against the transcript.
- Besides Anthropic, any OpenAI-compatible server (Ollama, vLLM, LM Studio,
  llama.cpp, LiteLLM, OpenAI, OpenRouter …) and Azure OpenAI, per workspace or
  server-wide. With a local model and transcription on your own server, no
  interview text leaves your network. AWS Bedrock and Google Vertex AI work
  through a LiteLLM proxy. See [docs/ai-providers.md](docs/ai-providers.md).
- Strict with weaker models: an answer in the wrong shape is an error and
  nothing is saved; answers and summaries say how many quotes weren't found in
  the transcripts; themes that point at no highlight are left out.
- Changing a workspace's AI provider or server removes its saved key unless a
  new one is entered, so a key is never sent somewhere new.
- A read-only MCP server so Claude and other assistants can search and quote
  your interviews.

### Accounts and data

- Email and password accounts, owner / editor / viewer roles, invite links,
  read or write API tokens, and `vaundro` admin commands on the server.
- Activity log and a log of who opened each transcript, both append-only and
  kept at least a year. On Railway, the platform's own audit log can be copied
  in too (`RAILWAY_AUDIT_TOKEN`).
- Export a whole workspace as a zip; delete a workspace or your own account.
- Idle sign-out. Web pages accept only a signed-in browser session, never an
  API token, and new tokens and invite links are shown once.

### Layout

- The workspace menu is a sidebar on the left: the workspace, its projects by
  name with the open one marked, Members and, for owners, the Admin pages. It
  folds to a narrow strip, and on phones and narrow windows it slides in from
  the left with a Menu button.
- Drop-downs that work from the keyboard, light and dark themes, and layouts
  checked down to 320 px wide.
- Deleting asks in a Vaundro box, not the browser's own. Tag suggestions,
  dates (a small calendar with a mouse; phones keep their own picker) and tag
  colours (ten swatches and Default) match the rest of the app.
- Edit tags saves every row with one Save tags button and warns before you
  leave with changes not saved.
- Long lists show 100 at a time with Show more; a project with many tags shows
  the first ten and a More tags list.
- Phones: activity and access logs as stacked entries, one search box on the
  search page, and a wider reading column.

### Running it

- Docker Compose setup; migrations run on start. Every setting in `.env`
  reaches the app and the transcription worker (Docker Compose 2.24 or newer).
- Documentation in `docs/`: installation, configuration (every setting),
  updating, backups, local AI, imports, MCP, the API and troubleshooting.
- Security policy: reports to security@vaundro.com with a reply within 7 days,
  supported versions, and `/.well-known/security.txt` on vaundro.com.
- Ready-made images for amd64 and arm64 at `ghcr.io/launchtik/vaundro`,
  published when a release is tagged, after the tests pass: a basic image
  (`0.1`) and one with transcription built in (`0.1-transcribe`). Speech models
  download on first use.
- Public demo mode (`DEMO_MODE=true`), with a short "Start here" guide and
  launch counts that are off by default and never on in a self-hosted install:
  daily totals of a few actions, no text and nothing about the visitor
  ([docs/analytics.md](docs/analytics.md)). New demos are limited per visitor address
  and per minute for everyone; on Railway the visitor's address comes from
  `X-Real-IP` (`CLIENT_IP_HEADER`).
- Hosted plans ($29 / $89 / $199 a month or $290 / $890 / $1,990 a year, a
  launch price of $19 / $59 / $149 a month for founding customers' first 12
  months or $190 / $590 / $1,490 for their first year on a yearly plan, and a
  14-day free trial) and Polar billing code, off unless
  `HOSTED=true`. Plans count editors only; viewers are free on every plan.

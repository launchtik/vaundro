# Feature inventory

What Vaundro actually does, checked against the code, the test suite and the public pages on
14 December 2026 (commit `e323e3c`, 318 tests passing against Postgres 16). Every public claim
(vaundro.com, the two comparison pages, the pricing table and FAQ, the demo, the README and
`docs/`) should agree with this file. When a feature changes, change this file in the same pull
request.

Status words:

- **Available**: works in a default install.
- **Available with configuration**: in the code and tested, but off until someone sets it up.
- **Experimental**: works, but built from documentation or synthetic tests only, so expect fixes
  once real files or real use show up.
- **Planned**: promised somewhere public, not built yet.
- **Not supported**: not in the code and not promised.

Evidence points at the code, a test or a document. "Checked" means it was run, not read.

## Licensing and distribution

| Capability | Status | Evidence |
|---|---|---|
| AGPL-3.0-or-later license | Available | `LICENSE`, `pyproject.toml` |
| Public source code | Available | `launchtik/vaundro` is public on GitHub; `repo_public = true` in `release.toml` |
| Released version | Available | `v0.1.0` tag and GitHub release; `CHANGELOG.md` "0.1.0" with its date |
| Ready-made Docker images (`ghcr.io/launchtik/vaundro`) | Available | Published by `.github/workflows/docker-image.yml` from the `v0.1.0` tag (`0.1`, `0.1-transcribe`); package public; README section on (`image_public`) |
| One-click Railway template | Available | Template `vaundro` in the maintainer's Railway workspace, published to the marketplace on 23 Dec 2026 (https://railway.com/deploy/vaundro), built from `deploy/railway/template.toml` and test-deployed on 18 Dec 2026; `railway_template` in `release.toml` shows the buttons |

## Self-hosting

| Capability | Status | Evidence |
|---|---|---|
| Docker Compose install (app + Postgres 16) | Available | `docker-compose.yml`, `Dockerfile`, README "Quick start". Needs Docker with Compose; a `SECRET_KEY` in `.env` is needed to save AI keys in the UI |
| Without Docker (Python 3.12+, Postgres 15+) | Available | README "Develop", `pyproject.toml` |
| Migrations run on start | Available | `Dockerfile` CMD runs `alembic upgrade head` |
| HTTPS | Available with configuration | Plain HTTP on port 8000; put a reverse proxy in front (README "HTTPS") |
| Backups and restore | Available with configuration | `pg_dump`/`pg_restore` steps in docs/backups.md; nightly encrypted copy to R2/S3 when `BACKUP_*` is set (`vaundro backup`, `/healthz/backup`) |
| Alerts by email | Available with configuration | `ALERT_EMAIL`: site down (`ALERT_WATCH_URL`), server errors, stale backup or audit copy, recordings with no worker; `vaundro alerts test|check` |
| Sample data | Available | `python -m app.demo` loads six sample interviews (`examples/sample-interviews/`) |

## Transcript imports

Four different ways to get an interview in. They are not the same thing:

| Way in | Status | Evidence |
|---|---|---|
| **File upload**: `.vtt`, `.srt`, `.docx`, `.txt`, `.md`, `.json`, `.csv`, one or many at once, up to 5 MB each | Available | `app/importers/transcripts.py` `SUPPORTED_EXTENSIONS`, `services.MAX_UPLOAD_BYTES`, `tests/test_formats.py`, `tests/test_e2e_sample_set.py` |
| **Pasted transcript** (text box on the project page, or `POST .../transcripts`) | Available | `app/api/projects.py`, `tests/test_transcripts_api.py` |
| **Recording transcription** (upload audio or video, get a transcript) | Available with configuration | See [Transcription](#transcription) |
| **Direct integrations** (connect an account and pull transcripts automatically) | Not supported | None in the code, and none promised: `docs/recorder-formats.md` says API/OAuth connections were left out on purpose (pricing table no longer lists them, 14 Dec 2026) |
| PDF transcripts | Not supported | `docs/recorder-formats.md` |
| Speakers, timestamps, title and date kept from the file | Available when the file has them | `transcripts.py`, `vtt.py`, `structured.py` |
| Anything unrecognised kept as plain text | Available | `transcripts.py` |

## Meeting platforms

All of these are **file exports or copied text**, read by the file upload or the paste box. None
is a direct integration.

| Tool | How it gets in | Status | Evidence |
|---|---|---|---|
| Zoom | `.vtt` upload with cue times and speaker labels | Fixture-tested, real export unverified | `tests/fixtures/recorders/zoom.vtt`, `docs/recorder-formats.md` |
| Microsoft Teams | `.vtt` or `.docx` upload, or copied text | Available (`.vtt`); Experimental (`.docx` layouts and copied text, from other importers' descriptions) | `docs/recorder-formats.md`, `tests/test_recorders.py` |
| Google Meet | `.docx` or `.txt` download of the transcript Doc | Fixture-tested, real export unverified | `tests/test_recorders.py`, `docs/recorder-formats.md` |
| Otter | `.txt`, `.docx`, `.srt` upload | Fixture-tested, real export unverified | `tests/test_recorders.py`, `docs/recorder-formats.md` |
| Fireflies | `.json`, `.csv`, `.md`, `.docx`, `.srt` upload | Fixture-tested, real export unverified | `structured.py`, `tests/test_recorders.py`, `docs/recorder-formats.md` |
| Grain | AI-optimized Markdown and standard `.md`, `.docx`, `.srt`, `.vtt` transcript upload | Fixture-tested, real export unverified | `tests/test_recorders.py`, `docs/recorder-formats.md` |
| Granola | `.docx` or text with `[00:00:00] Name: text` lines | Experimental (shares the Google Meet layout; no Granola-specific test or real file) | `transcripts.py` docstring, sample `05-priya-nair-agency.docx` |
| Tactiq | `.txt` upload | Experimental | `docs/recorder-formats.md` |
| Fathom | Copied transcript pasted or uploaded as `.txt`, or saved transcript JSON | Fixture-tested, real export unverified | `tests/test_recorders.py`, `docs/recorder-formats.md` |
| tl;dv | Copied transcript pasted or uploaded as `.txt` | Fixture-tested, real export unverified | `tests/test_recorders.py`, `docs/recorder-formats.md` |

## Transcription

| Capability | Status | Evidence |
|---|---|---|
| Audio or video upload transcribed on the server, CPU only | Available with configuration (`TRANSCRIBE=worker` or `app`; off by default) | `app/transcription/`, `docs/transcription.md`, `tests/test_transcription.py` |
| Accepted files | `.mp3 .m4a .wav .ogg .oga .opus .flac .aac .wma .amr .webm .mp4 .m4v .mov .mkv .avi .3gp` | `app/transcription/jobs.py` `AUDIO_EXTENSIONS` |
| Speakers told apart ("Speaker 1", "Speaker 2"), renamable | Available | `engine.py` (pyannote segmentation + TitaNet), `correct.py` |
| Models | `whisper-turbo` (default, 99 languages), `parakeet-v3` (25 European languages), `whisper-small` | `app/transcription/models.py`, `docs/transcription.md` |
| Accuracy gate | 12 English clips, synthetic voices; build fails above 3% words wrong or below 95% right speaker. Other languages, Korean included, not measured | `tests/test_transcription_quality.py`, `tests/qc/README.md` |
| Recording deleted after its transcript is made (or the job fails) | Available | `jobs.py` (`transcription_audio` row removed when the job ends) |
| Limits | 120 minutes, 500 MB by default; needs ~1.6–2.5 GB memory while working; models (~1 GB) downloaded once from sherpa-onnx releases, SHA-256 pinned | `docs/transcription.md`, `app/config.py` |
| Correct page (fix lines, rename speakers, highlights stay put) | Available | `app/transcription/correct.py`, routes `/p/{id}/t/{id}/correct` |
| Recording links ("Play at 12:34") to the team's own copy | Available | `app/recording.py`, `tests/test_recording_links.py`, migration 0011. Vaundro stores only the link |
| Video clips and highlight reels | Not supported | No code |
| Transcription on the public demo | Not supported | Demo blocks uploads (`app/demo_mode.py`) |
| Transcription on hosted plans | Built, included on every hosted plan; opens with the hosted plans | Worker runs on app.vaundro.com; 1-hour recording in about 28 minutes on 2 vCPUs (`docs/transcription.md`) |
| Monthly transcription hour limit per hosted plan | Built: 10, 40 and 150 hours, trial 2; 100 MB per file on the hosted service | `PLANS` in `app/billing/__init__.py`, `app/billing/usage.py`, `HOSTED_MAX_UPLOAD_MB`, `tests/test_transcription_hours.py` |

## AI providers

| Capability | Status | Evidence |
|---|---|---|
| Anthropic (default model `claude-opus-5-5`) | Available with configuration (needs a key) | `app/ai/providers.py`, `tests/test_ai.py` |
| Any OpenAI-compatible server (OpenAI, OpenRouter, Groq, Mistral, DeepSeek, Gemini's compatible endpoint …) | Available with configuration | `app/ai/openai_compat.py`, `tests/test_ai_openai.py` (against a local fake server) |
| Azure OpenAI | Available with configuration | `AzureOpenAIProvider`, `tests/test_ai_openai.py` |
| AWS Bedrock, Google Vertex AI | Available with configuration, through a LiteLLM proxy | `docs/ai-providers.md`; Vaundro only talks to LiteLLM's OpenAI-compatible API. Not tried with real Bedrock or Vertex accounts |
| Per-workspace or server-wide settings; keys encrypted with `SECRET_KEY`, last four shown | Available | `app/ai/settings.py`, `app/ai/keys.py` |
| Themes, interview summaries, questions answered with cited quotes; quotes checked against the transcript | Available with configuration | `app/ai/analysis.py`, `tests/test_e2e_ai_mcp.py` |
| Questions across projects: one answer with quotes from each chosen project, checked against the text; per-project quotes, interviews and participants; what the answer can't tell you (partial reading, projects with nothing quoted, the model's own limits); saved and shown only to people who can see every project it read; in the API and the workspace export; on the hosted service, Team and Business | Available with configuration | `app/ai/cross.py`, `app/cross_web.py`, migration 0030, `tests/test_cross_project.py` (stand-in provider). Not in MCP |
| Evidence checks: weigh a claim or a decision note against chosen projects; per-interview counts of for, against, both ways and read but not discussed, with what was said outright kept apart from what was inferred; contradicting quotes flagged with both sides cited, kept only when both quotes are found; never shown as percentages; saved, shown only to people who can see every project read; in the API and the workspace export; on the hosted service, Team and Business | Available with configuration | `app/ai/evidence.py`, `app/evidence_web.py`, migration 0032, `tests/test_evidence.py` (stand-in provider). Not in MCP |
| Suggested tags: the AI proposes the project's existing tags for passages and highlights of one interview, quotes checked against the text; an editor accepts or rejects each, nothing tagged before that, rejected ones never suggested again; review page per project; owners can turn it on for new interviews; in the API; every plan | Available with configuration | `app/ai/tag_suggest.py`, `app/tag_suggest_web.py`, migration 0046, `tests/test_tag_suggestions.py` (stand-in provider). Not in MCP. Not browser-checked |
| AI credits or AI billed by Vaundro | Not supported | Your provider bills you directly |

## Local AI

| Capability | Status | Evidence |
|---|---|---|
| Ollama, vLLM, LM Studio, llama.cpp `llama-server`, LocalAI, LiteLLM | Available with configuration (self-hosted) | `openai` provider, `docs/local-ai.md`. Tested against a fake OpenAI-compatible server, not yet against a real local model |
| Local or private AI addresses on the hosted service | Not supported | Refused when `HOSTED=true` (`app/ai/endpoints.py`, `AI_ALLOW_PRIVATE_URLS`) |

## Search

Checked by running `services.search` on the sample interviews (Postgres 16, 14 Dec 2026).

| Capability | Status | Evidence |
|---|---|---|
| Full-text search across transcripts and highlights, in one project or a whole workspace | Available | `app/services.py` `_SEARCH_SQL`, `tests/test_tags_search.py` |
| Matching | English word forms, not exact words: "pause" also finds "paused" and "pausing"; "invoice" finds "invoices" and "invoicing"; "pricing" finds "price" | Postgres `english` text search (`websearch_to_tsquery('english', …)`), migration 0001 |
| Phrases in quotes, `-word` to exclude, `or` | Available | Same. Checked: `invoice -pricing` and `invoice or pricing` work |
| Common words | Ignored, inside phrases too: `"too slow"` also matches "was slow"; searching `not` alone finds nothing | `english` stop-word list |
| Partial words or prefixes (`invoi`) | Not supported | Checked: no hits |
| Accented letters | Not folded: `cafe` and `café` are different words | No `unaccent` |
| Korean and other non-English text | Whole words only, no word forms: 가격 doesn't find 가격이 | `english` parser keeps Hangul words whole |
| Filter to highlights with one tag | Available | `tag_id` parameter (API); the web pages take several tags |
| Group results on the web pages by interview, project or tag, each group with highlights · interviews · participants; a highlight with two tags shows under both | Available | `app/search_view.py`, `tests/test_search_filters.py` |
| Filters on the web pages: project, tags, participants, one interview, interview date range, highlights or transcripts only; with a filter set, words can be left out to list highlights | Available | `app/search_web.py` `parse`, `tests/test_search_filters.py`. Unknown ids are dropped, private projects stay out. Not in the API or MCP yet |
| Saved searches, per person per workspace (up to 50), also for viewers and on a read-only plan | Available | `saved_searches` table, migration 0029, `tests/test_search_filters.py`. In the workspace export |
| How many people are behind a finding: highlights, interviews and participants side by side ("17 highlights · 8 interviews · 6 participants") in tag lists, a tag's highlights page, search results, AI themes and answers, the tags API and MCP `list_tags` | Available | `app/spread.py`, `tests/test_spread.py`. A participant is the name on an interview (case and spacing ignored, also across projects); an interview with no name counts as one person of its own and the page says so; a quote not linked to an interview counts as a highlight only. Quotes by the interviewer aren't told apart |
| Result count | Up to 100 on the web pages; API default 20 (`limit`) | `app/web.py`, `app/api/*.py` |
| Search by meaning: Words or Meaning on the search page and `by=meaning` in the API; built-in bge-small-en-v1.5 model on the server or a workspace's own OpenAI-compatible embeddings key; vectors in pgvector, kept up to date in the background; owner setting per workspace; off in the demo | Available with configuration (needs pgvector) | `app/meaning.py`, `app/meaning_web.py`, migration 0049, `tests/test_meaning.py`, `tests/test_meaning_real.py`, docs/search-by-meaning.md. Not in MCP. Not browser-checked |
| Decision notes: question, outcome, why, status, evidence for and against with the same counts, linked reports and findings, history; quotes kept and marked removed when a highlight is deleted; in the workspace export | Available | `app/decisions.py`, migration 0028, `tests/test_decisions.py`, docs/decisions.md |
| Decision tracking: an owner, the Implemented status, new matching evidence since the decision; on the hosted service, Team and Business | Available | `decision_tracking` in `app/billing/__init__.py`, `tests/test_decisions.py` |
| Comments and replies on highlights, interviews, reports and decision notes; @mentions of people who can see the project; an inbox for mentions, replies and decision owners; on the hosted service, Team and Business | Available | `app/comments.py`, migration 0031, `tests/test_comments.py`, docs/comments.md |
| Email for mentions, replies and new decision-note owners, each kind on or off per person; at most one email per discussion every 15 minutes; a stop link in every email that works without signing in, and one-click unsubscribe headers (RFC 8058); no comment text or quotes unless an owner allows them | Available | `app/notify_email.py`, `app/email_web.py`, migration 0035, `tests/test_notify_email.py`, docs/notifications.md |
| Weekly research digest: new interviews, highlights, reports and decision notes per project, the most used tags with how many interviews and participants they come from, tags back after a quiet month, decision notes still proposed; owners choose who gets it, weekly or every two weeks, and the day; each person sees only projects they can see; nothing sent when nothing is new; owners can email themselves a preview. On the hosted service, Team and Business | Available | `app/digest.py`, `tests/test_notify_email.py`, docs/notifications.md. Needs email set up. Not browser-checked |
| Recycle bin: deleted projects, interviews, highlights, tags, reports and decision notes kept 30 days (`BIN_DAYS`) and restored whole, with tags and quotes relinked; delete for good, empty (owners), hourly clean-up, all in the activity log; private-project items only for people on the project; on every hosted plan | Available | `app/recycle_bin.py`, `app/bin_web.py`, migration 0034, `tests/test_recycle_bin.py`, docs/recycle-bin.md |
| Version history for reports and decision notes: who changed what and when, read any earlier version, restore one (undoable); on the hosted service, Team and Business (versions kept on every plan) | Available | `app/versions.py`, `app/history_web.py`, migration 0034, `tests/test_versions.py`, docs/recycle-bin.md |
| Editing a report together: each section and finding saved on its own, the same part changed by two people shows both versions to put together (nothing lost), who changed each part last | Available | `app/reports.py`, migration 0042, `tests/test_report_collab.py`, docs/reports.md. Not browser-checked |
| Report templates: four built in (every plan); save a report as a template for one project or the workspace (Team and Business on the hosted service); private projects keep theirs; in the workspace export | Available | `app/report_templates.py`, `tests/test_report_collab.py`, docs/reports.md. Not browser-checked |
| Sharing a report outside the workspace: off until an owner turns it on; links with optional password and end date, names hidden unless chosen, revoke any time, every view logged; links stop when the plan loses it and owners are emailed; Team and Business on the hosted service | Available | `app/report_shares.py`, `app/share_web.py`, `tests/test_report_collab.py`, docs/reports.md. Not browser-checked |
| Branded reports: workspace logo (PNG or SVG, unsafe SVG refused), colour and footer on PDFs, Markdown downloads and shared pages. Approval before publishing: named reviewers, one approval needed before publish or share links, any change sends it back, in history and the activity log. Business on the hosted service | Available | `app/report_branding.py`, `app/report_review.py`, `app/report_settings_web.py`, migration 0058, `tests/test_report_branding_approval.py`, docs/reports.md. Not browser-checked |
| Client portals: an owner makes a portal per client, invites the client's people (portal accounts, not members; emailed one-time sign-in links), publishes chosen reports; clients read only those (names hidden) and comment, comments reach the inbox; revoking an item, a person or the portal works at once; views logged; approval holds reports. Business on the hosted service | Available | `app/portals.py`, `app/portals_web.py`, migration 0059, `tests/test_portals.py`, docs/client-portals.md. Not browser-checked |
| Version history for interviews and tags: text, details and line times of an interview, and a tag's name, colour, description and highlights; restoring an interview moves its highlights and AI citations onto the restored words, or marks them changed; tag restores leave private projects the person can't see alone. Team and Business on the hosted service | Available | `app/versions.py`, `app/history_web.py`, migration 0043, `tests/test_versions_transcripts_tags.py`. Not browser-checked |
| Scheduled workspace exports: weekly or monthly, the newest 4 kept for owners to download, an optional email with a link only; audit log and access log entries. Team and Business on the hosted service | Available | `app/scheduled_exports.py`, `app/scheduled_exports_web.py`, migration 0043, `tests/test_scheduled_exports.py`, docs/export-import.md. Not browser-checked |
| Retention rules: per workspace, interviews older than 1 to 120 months archived (read-only, out of lists and search) or deleted after an emailed 7-day notice through the recycle bin; preview of the next run; daily job under an advisory lock; audit log entries; stops when the plan loses it. Business on the hosted service | Available | `app/retention.py`, `app/retention_web.py`, migration 0054, `tests/test_retention.py`, docs/retention.md. Not browser-checked |
| Slack notifications: owners paste a Slack incoming-webhook address (stored encrypted, never shown again) and pick events (interview added, highlight tagged, report published, the urgent and review automations); a short message with a link back, quotes and private projects only when ticked; retries, auto turn-off and test button shared with webhooks. Team and Business | Available | `app/integrations/slack.py`, `app/integrations/web.py`, migration 0055, `tests/test_integrations_slack.py` (faked sender), docs/integrations.md. Not browser-checked, not tried against a real Slack workspace |
| Scheduled reports: owners email a report weekly or monthly to everyone who can see its project or to the owners; links to the report, PDF and Markdown only, never the text; private projects only to their people; a stop link per report. Team and Business | Available | `app/integrations/report_schedule.py`, `app/integrations/web.py`, migration 0055, `tests/test_integrations_reports.py`, docs/integrations.md. Not browser-checked |
| Notion export: owners save a Notion internal-integration token (encrypted, never shown again) and a parent page; "Export to Notion" on a report makes a page with its findings and quotes from the report Markdown, sent 100 blocks at a time. Team and Business | Available | `app/integrations/notion.py`, `app/integrations/web.py`, migration 0055, `tests/test_integrations_notion.py` (faked sender), docs/integrations.md. Not browser-checked, not tried against a real Notion workspace |
| Google Drive import: editors sign in with Google and import up to 20 .docx, .txt, .vtt files or Google Docs into a project like an upload; access token only in an encrypted cookie (under an hour), nothing stored. Off unless GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET are set. Team and Business | Available (off on the hosted service until a Google OAuth client is set up and verified) | `app/integrations/drive.py`, `app/integrations/web.py`, `app/templates/drive_import.html`, `tests/test_integrations_drive.py` (faked Google), docs/integrations.md. Not tried against real Google |
| Automations, switched on by owners on one page: an AI summary of every new interview and suggested tags after a recording is transcribed (only on the workspace's own AI key, never the server's), a notice when a highlight gets the urgent tag, a review task with links when a tag comes up in N interviews of a project (5 by default, once per tag and project), a notice when a report is published; inbox and email, only to people who can see the project; links to the digest settings. Team and Business | Available | `app/automations.py`, `app/automations_web.py`, migration 0050, `tests/test_automations.py` (stand-in provider), docs/automations.md. Not browser-checked |
| Organization admin (Business on the hosted service): `/org` for the payer and the organization admins they add; every covered workspace's people and roles, who is in more than one, open invites; add someone to several workspaces at once, change a role, remove someone from all; audited in each workspace; no research shown; `/org/usage` with hours used and left across the plan and per workspace, members per workspace, API token use and a 6-month history (numbers only) | Available with configuration | `app/org.py`, `app/org_web.py`, migration 0051, `tests/test_org.py`, `tests/test_org_usage.py`, docs/organization.md. Not browser-checked |
| Security alerts to workspace owners (Business on the hosted service): many interview views or exports by one person in a short time, a new API token, a sign-in from a new device, two-factor sign-in turned off, someone joining from outside the expected email domains; inbox and email, once per window; adjustable limits; built from the activity and access logs only | Available | `app/security_alerts.py`, `app/security_alerts_web.py`, migration 0053, `tests/test_security_alerts.py`, docs/organization.md. Not browser-checked |
| Organization AI policy (Business on the hosted service): allowed AI providers and servers for the plan's workspaces, refused when a workspace saves settings outside them; instructions added to every AI answer; AI calls per workspace this month on `/org/usage` | Available with configuration | `app/org_ai.py`, `app/org_web.py`, migration 0053, `tests/test_org_ai.py`, docs/organization.md. Not browser-checked |
| Organization templates (Business on the hosted service): `/org/templates`; save a covered workspace's workspace tags, own question templates and workspace report templates (saver must be a member; project-only items never taken), add to any covered workspace or a new project, only what's missing; audited | Available with configuration | `app/org_templates.py`, `app/org_web.py`, migration 0057, `tests/test_org_templates.py`, docs/organization.md#templates. Not browser-checked |
| Redacting sensitive details: emails, phone numbers, addresses, names, card/bank/account/ID numbers and own terms, listed with context before a person ticks and confirms; also replaced in the interview's version history, report and decision quotes, AI results, the recycle bin and stored webhook messages; not anonymization. Own terms on Team and Business, workspace rules on Business | Available | `app/redaction.py`, `app/redaction_web.py`, migration 0045, `tests/test_redaction.py`, docs/redaction.md. Not browser-checked |

## Dovetail migration

| Capability | Status | Evidence |
|---|---|---|
| Transcripts from Dovetail as `.vtt` files | Available | File upload, `vtt.py` |
| Highlights and tags from Dovetail's highlights CSV, with a preview, hand-mapped columns and re-import without duplicates | Experimental | `app/importers/dovetail_csv.py`, `tests/test_dovetail_csv.py`. Column names are guesses (`HEADER_ALIASES`): never checked against a real Dovetail export. Checked against large synthetic exports only: `docs/dovetail-import-validation.md` |
| Placing a highlight on its passage | Only when the CSV row names the transcript or the quote appears in exactly one transcript; otherwise kept unlinked with its source | `dovetail_csv.py`, README "Importing from Dovetail" |
| Dovetail notes, docs, insights, video | Not supported | Dovetail has no portable full export (CLAUDE.md) |
| Import through Dovetail's API with a key | Planned (internal note only) | CLAUDE.md "API-key importer is next"; not promised publicly |

## MCP

| Capability | Status | Evidence |
|---|---|---|
| Read-only MCP server over stdio (`vaundro-mcp`, `python -m app.mcp_server`) | Available (self-hosted) | `app/mcp_server.py`, `tests/test_mcp.py` |
| Over HTTP (`--http`), Bearer token per request | Available with configuration | `app/mcp_server.py` |
| Tools | `list_projects`, `list_transcripts`, `search`, `get_transcript`, `list_tags`, `get_highlights` | `app/mcp_server.py` |
| Permissions | Acts as one account through its API token; sees exactly that account's workspaces; never writes; never calls an AI provider; `get_transcript` is logged in the access log | `_allowed()`, `READ_ONLY` annotations, `app/access_log.py` |
| Writing through MCP (create highlights, tags) | Not supported | |
| MCP inside the web app at `/mcp` (`MCP_HTTP=true`), Bearer token | Available with configuration | `app/mcp_server.py`, `tests/test_mcp_web.py`, `docs/mcp.md` |
| MCP for the hosted service (app.vaundro.com) | Built (`MCP_HTTP`); opens with the hosted plans | `docs/mcp.md`; requests a minute per plan (`app/billing/ratelimit.py`) |

## API

| Capability | Status | Evidence |
|---|---|---|
| JSON API under `/api/v1`, OpenAPI docs at `/docs` | Available | `app/main.py` |
| Authentication | Browser session cookie, or `Authorization: Bearer vd_...` API token (read or write) created under Account | `app/auth.py`, `app/api/deps.py` |
| Endpoints | `/me`; workspaces (list, create, get, delete, export, audit, access log, search); projects; tags; transcripts (paste, upload, batch upload, list, get, edit, delete); highlights (create, list, edit, delete, add or remove tags); project search; Dovetail CSV import; AI settings, themes, summary, ask, saved results, theme to tag, questions across projects; recordings (queue, list, status, remove) | `app/api/*.py`, `app/transcription/routes.py` |
| Members, invites, API tokens, passwords through the API | Not supported (web pages and the `vaundro` CLI only) | `app/web_auth.py`, `app/cli.py` |

## Security

| Capability | Status | Evidence |
|---|---|---|
| Passwords hashed with Argon2id; login throttle (10 tries in 15 min per email or IP, in memory; account-page password checks count too) | Available | `app/auth.py`, README |
| Sessions: 30 days max, 2 hours idle; HttpOnly, SameSite=Lax, Secure over HTTPS; only SHA-256 hashes stored | Available | `app/auth.py` |
| Roles per workspace (owner, editor, viewer); non-members get 404 | Available | `app/api/deps.py`, `tests/test_auth.py` |
| Service accounts: non-person workspace members (editor or viewer) with their own API tokens, no web sign-in, listed apart on Members; Business on the hosted service | Available | `app/service_accounts.py`, `app/service_accounts_web.py`, migration 0056, `tests/test_service_accounts.py`, docs/api.md. Not browser-checked |
| Roles on one project (an owner makes a member viewer or editor on one project) and custom roles (named roles from a fixed list of permissions, given to viewers); every project route decides through `auth.project_workspace_role`; on the hosted service Team and Business, custom roles Business; a smaller plan keeps lowering roles and stops raising ones | Available | `auth.project_role`, `auth.area_for`, `app/roles_web.py`, migration 0060, `tests/test_project_roles.py`, docs/roles.md. Not browser-checked |
| Private projects: only workspace owners and the people added see them, in every page, search, tag count, API call and MCP tool; on the hosted service, making one private and adding people is Team and Business | Available | `auth.can_see_project`, `auth.hidden_project_ids`, migration 0017, `tests/test_private_projects.py` |
| Same-site check on browser form posts; security headers | Available | `app/main.py` |
| Activity (audit) log and transcript access log, append-only for a year | Available | `app/audit.py`, `app/access_log.py`, migrations 0005–0006 |
| Log filters (who, what, dates) and CSV download for both logs; on the hosted service, Team and Business plans only | Available | `app/log_tools.py`, `/w/{slug}/audit.csv`, `/w/{slug}/access.csv` |
| Organization API tokens (`/org/tokens`): every token in a Business plan's workspaces with who, scope and last use; revoke | Available (hosted Business) | `app/org_tokens_web.py`, `tests/test_service_accounts.py`, docs/organization.md. Not browser-checked |
| Audit streaming: every new activity log entry sent to an owner's https address as the `audit.event` webhook, signed, retried, private addresses refused; Business on the hosted service | Available | `app/audit_stream.py`, `app/webhooks.py`, `tests/test_service_accounts.py`, docs/webhooks.md. Not browser-checked |
| Railway audit log copy | Available with configuration (`RAILWAY_AUDIT_TOKEN`) | `app/railway_audit.py`. No alert if a copy fails |
| No telemetry, analytics or update checks | Available | Outbound calls only in AI providers, Railway audit copy, Polar billing and the model download (`grep` of `httpx` use) |
| Single sign-on (SAML/OIDC), SCIM | Planned (Business) | Not in the code |
| Encryption of interview text at rest | Not supported by Vaundro itself | Only AI keys are encrypted by the app; disk or database encryption is the host's |
| Security reports (SOC 2 and the like) | Not supported | |
| Sending email: password reset links, the open sign-up address check, hosted billing notices | Available when set up (SMTP) | `app/mail.py`, `app/email_links.py`, `app/billing/notices.py`, docs/email.md |
| Terms checkbox at sign-up, accepted version recorded, agree again when terms change | Available when set up (TERMS_URL, TERMS_VERSION) | `app/terms.py`, docs/configuration.md |
| Emailing invites | Available when email is set up; 20 a day per workspace; the owner always sees the link too | `app/invite_mail.py` |

## Data ownership

| Capability | Status | Evidence |
|---|---|---|
| Workspace export as a zip (transcripts as text and JSON, highlights and tags as CSV and JSON, saved AI results, answers across projects and evidence checks, reports, decision notes, comments and mentions, saved searches, members and roles, who may see private projects; a checksum for every file; never AI keys, passwords, two-factor secrets, API tokens or invite links) | Available (owners) | `app/export.py`, `docs/export-import.md` |
| Import of that export into an empty workspace on another (or the same) Vaundro: checked before anything is written, refused if edited, damaged or from a newer Vaundro; members only if the owner asks and they have an account; private projects stay private | Available (owners, every plan; web and API) | `app/workspace_import.py`, migration 0033, `tests/test_workspace_import.py`. Not checked in a browser yet |
| Delete a workspace, delete your own account | Available | `app/deletion.py` |
| What stays after deletion | Activity and access log entries (emails, IP addresses, transcript titles, no transcript text) for at least a year, by design | migrations 0005–0006, `vaundro prune-logs` |
| Recordings kept after transcription | Not supported (deleted) | `app/transcription/jobs.py` |
| Uploaded transcript files | Only the extracted text and the file name are kept | `services.transcript_from_upload` |
| Demo copies | Deleted 24 hours after they were made | `DEMO_TTL_HOURS` |

## Hosted service

| Capability | Status | Evidence |
|---|---|---|
| Manual staging browser checks | Available with a dedicated test account | `.github/workflows/staging-e2e.yml`, `tests/browser/`, `docs/releases.md` |
| Hosted plans with payments | Planned, 7 January 2027. Plan and billing code is built and off (`HOSTED=false`); not tested against a real Polar account | `app/billing/`, `docs/hosted.md` |
| Hosting region | Railway, United States (US East) | Pricing FAQ, comparison pages |
| Nightly backups on the hosted service | Running since 18 Dec 2026 (encrypted copy to R2); restore drill done the same day | `/healthz/backup`, `docs/backups.md` |
| Waitlist | Closed 19 Dec 2026, removed from the site; no launch email; Kit list to be deleted by 6 Feb 2027 | `site/privacy.html` |
| Public demo | Available | demo.vaundro.com, `DEMO_MODE=true`, prepared AI answers, no uploads |

## Pricing

Before Donghwa enables
`paid_plans` in `release.toml`, the plan buttons open the demo. The enabled pages show monthly transcription hours,
Starter and Team trial links and a Business contact link (`tests/test_release_config.py`).

Limits live in `PLANS` in `app/billing/__init__.py` and in `site/index.html`.

| Plan | Monthly | Launch price (first 12 months) | Yearly | Yearly launch price (first year) | Workspaces | Editors | Viewers |
|---|---|---|---|---|---|---|---|
| Self-hosted | $0 | | | | Unlimited | Unlimited | Unlimited |
| Starter | $29 | $19 a month | $290 | $190 | 1 | 3 | Free, unlimited |
| Team | $89 | $59 a month | $890 | $590 | 1 | Unlimited | Free, unlimited |
| Business | $199 | $149 a month | $1,990 | $1,490 | Up to 5 | Unlimited | Free, unlimited |

- Launch price: for founding customers, for their first 12 months on a monthly plan or their
  first year on a yearly plan, while the launch offer is open (Polar discounts,
  `POLAR_LAUNCH_DISCOUNT_*`; monthly and yearly share one limit). Billing shows "Founding customer".
- Free trial: 14 days for a person's first hosted workspace (`users.trial_used_at`), Team limits, no card (`HOSTED_TRIAL_DAYS`).

- AI is billed by the customer's own provider on every plan.
- A workspace without a working plan becomes read-only; nothing is deleted.
- Transcription hours (10, 40, 150 a month; trial 2) and API and MCP requests a minute (60, 120, 300) are set in `PLANS`. No storage or project limits.

## Roadmap

| Item | Status | Where it's mentioned |
|---|---|---|
| Hosted plans | Planned, 7 January 2027 | Site, README, comparison pages |
| Single sign-on | Planned (Business) | Pricing table, comparison pages |
| Direct connections to note-takers and meeting recorders | Not planned | Dropped from the pricing table 14 Dec 2026; `docs/recorder-formats.md` |
| One-step import of a workspace export | Available (see Data ownership) | Pricing table, FAQ, security page, roadmap |
| Hosted MCP | Built, opens with the hosted plans | Pricing table, `docs/mcp.md` |
| Video clips and highlight reels | Not supported | Comparison pages say "not yet" |
| Writing through MCP | Not supported | Dovetail page says Vaundro's MCP is read-only |
| Evidence-aware AI, questions across projects | Available (see AI providers) | Roadmap "Built since 0.1.0" |
| Semantic search | Not supported (idea) | Roadmap "Under consideration" |

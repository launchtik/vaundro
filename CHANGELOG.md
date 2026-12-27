# Changelog

What changed in each Vaundro release, newest first. Upgrading is described in
[docs/updating.md](docs/updating.md); migrations run on start.

<!-- release:if not released (off)
## 1.0.1 (not yet released)
release:end -->
<!-- release:if released | release_date=2026-12-29
## 1.0.1 ({{release_date}})
release:then -->
## 1.0.1 (2026-12-29)
<!-- release:end -->

Security fixes. The first two were reported privately by Erlend Røsvik, Intelliapp AS; checking the
rest of the code for the same mistakes found the others. No migration and no new setting: update as
usual ([docs/updating.md](docs/updating.md)).

- **Sign-in with Google, Apple or GitHub** no longer joins an existing account whose address nobody has
  checked. On a server with a provider set up and no check of new addresses (no email set up, or
  `EMAIL_CHECK_SIGNUPS=false`), someone could sign up with another person's address, by open sign-up or
  an invite link, and keep their password to the account after that person first signed in with a
  provider. Such an account is now asked for its password first and links the provider on its account
  page, or resets the password by email. Providers already linked keep working.
- **Tags shared with every project** can't be renamed or recoloured from a project page any more by
  someone who is an editor of that project only, or whose custom role covers highlights. Edit tags now
  lists only the tags a person can change.
- **The sign-up check** (servers with email set up): opening the link in the confirmation email is no
  longer enough on its own. It works in a browser logged in to the new account; anywhere else it asks
  for the password first. Before, someone could sign up with another person's address, and that person
  (or a mail scanner) opening the link switched on an account the first one had the password to.
  Signing in with a provider now settles it too: the account goes to the person whose address the
  provider checked, and the password from the sign-up stops working.
- **Adding people by address** (Members, organization admin, workspace import): with open sign-up, an
  account whose address was never checked isn't added straight away any more, since it may not belong
  to the person you mean. Members gives you an invite link to send instead.
- **Report templates for every project, and collections**, can't be added to or deleted by an editor of
  one project only.
- **An editor made a viewer on one project** can no longer change that project's own tags, or retag its
  highlights, through the workspace's tags, tagging rules, tag history or API.

If your server had a provider set up without a check of new addresses, list the accounts made with a
password that also have a provider linked:

```sql
SELECT u.email, i.provider, i.created_at FROM users u JOIN user_identities i ON i.user_id = u.id
WHERE u.password_hash IS NOT NULL AND u.email_confirmed_at = u.created_at;
```

Where the person didn't choose that password themselves, `vaundro reset-password EMAIL` replaces it, logs
the account out everywhere and revokes its API tokens. Then check the providers and two-factor sign-in
on its account page.

## 1.0.0 (2026-12-23)

Vaundro is stable from this release on: an update within 1.x won't break your setup without a
note here first. It brings self-hosted servers level with the hosted service: search by meaning,
research reports, keyboard shortcuts, comments and notifications, client portals, organization
admin, nightly backups, email and alerts. Everything below has been running on the hosted
service and the demo.

### Upgrading from 0.1.0

- **Back up first** ([docs/backups.md](docs/backups.md#making-a-backup)). Migrations 0015 to 0061
  run when the app starts and only move forward: going back to 0.1.0 means restoring the backup.
- **Docker Compose from the repository**: `git pull` changes the database image in
  `docker-compose.yml` from `postgres:16` to `pgvector/pgvector:pg16`, a drop-in replacement that
  keeps the same data volume. `docker compose up -d --build` pulls it (add `--profile transcribe`
  if you run the worker).
- **Ready-made image**: change `ghcr.io/launchtik/vaundro:0.1` to `:1.0`, and the worker's
  `0.1-transcribe` to `1.0-transcribe`. The `0.1` tags stay at 0.1.0.
- **Railway**: change the Vaundro service's image to `ghcr.io/launchtik/vaundro:1.0` and deploy,
  then the worker to `1.0-transcribe` ([docs/updating.md](docs/updating.md#on-railway)).
- **Your own Postgres**: search by meaning needs pgvector. Without it, search by meaning stays
  off and says why, and word search works as before. If you add pgvector later, run
  `vaundro meaning setup` ([docs/search-by-meaning.md](docs/search-by-meaning.md)).
- No new setting is required. The features under "Hosted plans" only apply with `HOSTED=true`;
  on your own server everything is on.

### Research

- Transcript imports keep fractional timestamps in recorder text and Markdown, read linked Grain
  timestamps, and recover Fireflies speaker names from the JSON speaker list. The import guide
  covers Zoom, Google Meet, Otter, Fireflies, Grain, Fathom and tl;dv
  ([docs/imports.md](docs/imports.md)).
- Search by meaning: choose **Meaning** on the search page to find what people said in other words
  ("too expensive" finds "the price put me off"). It runs on a small built-in model on your own server,
  or on a workspace's own OpenAI-compatible embeddings key, and needs pgvector in Postgres:
  `docker-compose.yml` now uses the `pgvector/pgvector:pg16` image, a drop-in replacement for
  `postgres:16` ([docs/search-by-meaning.md](docs/search-by-meaning.md)).
- Keyboard shortcuts: `/` search, `j` and `k` through highlights, interviews and results, `o` to open,
  `h` for a new highlight, `t` to tag one, `n` and `p` for the next and previous interview, `g` then a key to
  go to the inbox, projects or highlights. `?` lists them; they can be turned off
  ([docs/keyboard-shortcuts.md](docs/keyboard-shortcuts.md)).
- Research reports: findings with the quotes for and against them, as a page, a PDF or
  Markdown. "Copy with source" on any quote ([docs/reports.md](docs/reports.md)).
- Editing a report together: each section and finding saves on its own, and when two people
  change the same part both versions are shown to put together. Report templates, four built in
  and your own. Links that share a report outside the workspace, off until an owner turns them
  on, with optional password and end date, revoking and a view log
  ([docs/reports.md](docs/reports.md)).
- Client portals (Business on the hosted service): owners make a portal for a client, invite the
  client's people by email and publish chosen reports to it. Clients sign in with an emailed link, read
  only what was published to them and can comment; their comments land in the team's inbox. Taking a
  report or person out, or closing the portal, works at once, and every view is logged.
  Exporting a report to Notion now waits for approval too, when approval is on.
- Branded reports: a workspace's logo (PNG or SVG), colour and footer line on report PDFs, Markdown
  downloads and shared report pages. Optional approval before publishing: owners name reviewers,
  a report then needs one reviewer's approval before it can be marked published or shared, and any
  change sends it back to review; each step is in the report's history and the activity log. On the
  hosted service, Business ([docs/reports.md](docs/reports.md#branding-and-approval)).
- Decision notes: the question, what was decided and why, its status, evidence for and
  against, and the reports behind it, with a history. Owners, the Implemented status and new
  evidence since the decision on top ([docs/decisions.md](docs/decisions.md)).
- Search results grouped by interview, project or tag, with filters (project, tags,
  participant, interview, dates, highlights or transcripts only) and saved searches.
- Highlight counts come with how many interviews and participants they are from
  ("17 highlights · 8 interviews · 6 participants"), in tag lists, search, AI answers, the API
  and MCP.
- Questions across several projects at once, with checked quotes from each.
- Evidence checks: weigh a claim or decision against chosen projects, interview by
  interview, with contradicting quotes shown side by side.
- Citations open the transcript at the quoted words.
- Version history for interviews and tags, with restore; restoring an interview moves its
  highlights and cited quotes onto the restored text ([docs/recycle-bin.md](docs/recycle-bin.md)).
- Scheduled workspace exports, weekly or monthly, kept for owners to download, with an
  optional link-only email ([docs/export-import.md](docs/export-import.md)).
- Collections: shared sets of highlights from any project that the team keeps adding to
  ([docs/collections.md](docs/collections.md)).
- AI history for the whole team, the team's own AI instructions, and research question
  templates next to every question box ([docs/team-ai.md](docs/team-ai.md)).
- Comments and replies on highlights, interviews, reports and decision notes, @mentions and an
  inbox ([docs/comments.md](docs/comments.md)).
- Email for mentions and replies, and a weekly research digest, each with a stop link that
  works without signing in ([docs/notifications.md](docs/notifications.md)).
- Recycle bin: deleted projects, interviews, highlights, tags, reports and decision notes kept
  30 days and restored whole. Version history for reports and decision notes
  ([docs/recycle-bin.md](docs/recycle-bin.md)).
- Import a workspace export into a new, empty workspace on any Vaundro
  ([docs/export-import.md](docs/export-import.md)).
- Duplicate-safe imports: an interview whose text is already in the project is held back on a
  preview until you add it anyway; every upload and Dovetail import keeps a report (added,
  skipped, failed and why, highlights not placed and why) and can be undone as a whole into the
  recycle bin. The Dovetail preview lets you match sources to interviews and reads start and end
  times ([docs/imports.md](docs/imports.md)). In the API, adding one interview whose text is
  already in the project now answers 409 unless `allow_duplicate` is sent, and `upload-batch`
  skips such files unless `duplicates=allow`.
- First run: a sample project and a three-step walk through the first highlight and question.
- Webhooks: signed calls to your own https address when an interview is added, a highlight is
  tagged or a report is published, with retries, a delivery log and a test button. Reports can be
  marked published ([docs/webhooks.md](docs/webhooks.md)).
- Tagging rules: phrases that put a tag on new highlights, with a preview, no AI
  ([docs/tag-rules.md](docs/tag-rules.md)).
- Redacting sensitive details: emails, phone numbers, addresses, names, card and account numbers
  and your own terms, found and listed first, replaced only once a person confirms. The words also
  go from the interview's saved versions, quotes, AI results and the recycle bin. Not
  anonymization ([docs/redaction.md](docs/redaction.md)).
- Suggested tags: the AI reads an interview and proposes which of your existing tags fit which
  passages; an editor accepts or rejects each one, and nothing is tagged before that. Owners can
  turn it on for every new interview ([docs/tag-suggestions.md](docs/tag-suggestions.md)).
- Automations (Team and Business): owners switch on ready-made automations on one page. An AI
  summary for every new interview, suggested tags after a recording is transcribed (both only on
  the workspace's own AI key), a notice when a highlight gets the tag you mark urgent, a review task
  with links when a tag comes up in five interviews of a project, and a notice when a report is
  published. Notices go to the inbox and by email, and only to people who can see the project
  ([docs/automations.md](docs/automations.md)).
- Slack (Team and Business): owners paste a Slack incoming-webhook address and pick the events
  to post (new interviews, tagged highlights, published reports, the urgent and review
  automations). Messages carry titles and a link back, never interview text; quotes and private
  projects only when ticked ([docs/integrations.md](docs/integrations.md)).
- Scheduled reports (Team and Business): owners email a report weekly or monthly to everyone who
  can see its project, or to the owners. The email links to the report, its PDF and its Markdown,
  never its text, and each one has a stop link.
- Notion export (Team and Business): owners connect a Notion internal integration (token stored
  encrypted, never shown again) and use "Export to Notion" on a report to make a Notion page with
  its findings and quotes.
- Google Drive import (Team and Business): editors import .docx, .txt, .vtt files and Google Docs
  from their Drive into a project, like an upload. Off until the server has a Google OAuth client
  (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).

### Accounts and security

- Sign in with Google, Apple or GitHub. Once a server sets up a provider, the log-in page leads with its button and
  "Sign in with email" opens the usual form. Accounts link only on a verified matching address, two-factor sign-in
  still asks for its code, and the account page lists linked providers with Unlink
  ([docs/configuration.md](docs/configuration.md#sign-in-with-google-apple-and-github)). Off unless set up.
- Roles on one project and custom roles: an owner can make someone a viewer or an editor on one
  project, and on Business make named roles such as "Researcher" that change only interviews and
  highlights, say. A smaller plan keeps the roles that narrow access and stops the ones that widen it
  ([docs/roles.md](docs/roles.md)).

- Retention rules (Business): owners set how long interviews are kept; older ones are archived
  (read-only, hidden from lists and search) or deleted after a week's notice by email, through the
  recycle bin. A preview shows what the next run does ([docs/retention.md](docs/retention.md)).
- Two-factor sign-in with an authenticator app and 10 recovery codes;
  `vaundro reset-2fa` on the server.
- Owners can require two-factor sign-in and limit which email domains can join.
- The Account page lists signed-in devices; log out one or all the others.
- Private projects: only owners and the people added see them, everywhere including search,
  the API and MCP.
- Filters and CSV download for the activity and access logs.
- Invites can be emailed (20 a day per workspace).
- Terms at sign-up, with the accepted version recorded (`TERMS_URL`, `TERMS_VERSION`).
- Security pass: a content security policy and other headers, limits on new accounts and setup
  tokens, and reset links that stop working after a password change.
- Deleting an account removes every invite holding its address; tests check what remains.
- Organization API tokens (`/org/tokens`): the payer and organization admins of a Business plan see
  every token in its workspaces and can revoke any of them ([docs/organization.md](docs/organization.md)).
- Service accounts: owners add non-person members with an editor or viewer role and their own API
  tokens; they can't sign in to the web app ([docs/api.md](docs/api.md)). Business on the hosted service.
- Audit streaming: a webhook address can get every new activity log entry, signed and retried like
  other webhooks ([docs/webhooks.md](docs/webhooks.md)). Business on the hosted service. Migration 0056.

### Help

- Errors from AI providers and failed recordings say what they mean and what to try, also on
  one page at `/help`.
- Support requests at `/support`, answered by the server's operators at `/ops/support`
  ([docs/support.md](docs/support.md)).

### Running it

- A restart earlier in the day no longer makes the server skip that night's database copy.
  Alerts: a service without a check's settings (such as a transcription worker with no backup
  settings) no longer sends "Resolved" for that check every few minutes.
- Email: password reset links, the sign-up address check and notices, over SMTP or Resend's
  HTTPS API where SMTP is blocked ([docs/email.md](docs/email.md)).
- Nightly encrypted database copy to Cloudflare R2 or S3 (`BACKUP_*`), checked at
  `/healthz/backup`, with a tested restore and a restore drill
  ([docs/backups.md](docs/backups.md)). The image now has the PostgreSQL 18 tools, so it can
  back up Postgres 18 servers.
- Alerts by email when the site is down, errors pile up, a backup stops, recordings wait,
  email bounces or a day costs far more than usual ([docs/alerts.md](docs/alerts.md)).
- Optional error reports to your own Sentry project, cleaned of personal details
  ([docs/error-reports.md](docs/error-reports.md)).
- Crashed recordings are tried again once.
- The MCP server can run inside the web app at `/mcp` (`MCP_HTTP=true`)
  ([docs/mcp.md](docs/mcp.md)).
- Transcription: workspaces take turns in the queue, and correcting a line no longer moves a
  highlight onto other words. Measured speed: a 1-hour recording in about 28 minutes on 2 vCPUs
  ([docs/transcription.md](docs/transcription.md)).
- Operator dashboard for the server's admins: customers, usage and health, no interview
  content ([docs/admin-dashboard.md](docs/admin-dashboard.md)).
- The operator dashboard estimates this month's costs and margin per plan from the monthly bills
  set in `COST_*_USD` and the audio hours transcribed.
- New guides: [using the hosted service](docs/hosted-guide.md), an [FAQ](docs/faq.md) and
  [Claude and MCP](docs/mcp.md).
- Railway: step-by-step setup from the ready-made image, adding the transcription worker,
  and updating ([docs/installation.md](docs/installation.md#deploy-on-railway)). The
  one-click "Deploy on Railway" button (README, homepage, installation guide) deploys a
  template built from the same spec (`deploy/railway/template.toml`).

### Website

- When paid plans open, compare monthly transcription hours, start a Starter or Team trial,
  or contact us about Business.

### Hosted plans

Only with `HOSTED=true`: transcription hours (10, 40 and 150 a month) and API and MCP
requests a minute per plan, 80% and 100% hour emails, read-only instead of deleted when a plan
ends, owners choosing who stays an editor after a downgrade, cancel and undo, a confirmation page after paying, payments and
invoices on Billing, a usage page, and a private staging copy ([docs/hosted.md](docs/hosted.md),
[docs/releases.md](docs/releases.md)).
- The hosted service answers MCP at `https://app.vaundro.com/mcp`: connect Claude Code or
  Claude Desktop with an API token ([docs/mcp.md](docs/mcp.md)).
- Organization admin (Business): the person who pays, and the organization admins they add, see
  everyone's roles across the plan's workspaces on one page, add someone to several workspaces at once,
  change roles and remove someone from all of them, with each change in every workspace's activity log.
  It shows no research ([docs/organization.md](docs/organization.md)). Migration 0051.
- Security alerts (Business): workspace owners get an inbox line and an email when one person opens
  many interviews or exports the workspace several times in a short time, makes an API token, signs in
  from a new device or turns two-factor sign-in off, or when someone from outside the expected email
  domains joins. Limits are adjustable under **Security alerts** in workspace settings. Built from the
  activity and access logs, with no new tracking ([docs/organization.md](docs/organization.md)).
- Organization AI policy (Business): on `/org`, choose which AI providers and AI servers the plan's
  workspaces may use, and add instructions to every AI answer; a workspace can't save AI settings
  outside the policy. `/org/usage` counts AI calls per workspace this month. Migration 0053.
- Organization usage (Business): `/org/usage` shows the plan's transcription hours used and left, per
  workspace and in total, editors and viewers in each workspace, API token use and a 6-month history, beside
  the AI calls. Numbers only ([docs/organization.md](docs/organization.md#usage)).
- Organization templates (Business): at **Organization > Templates** (`/org/templates`), save one
  workspace's tags, question templates and report templates, then add them to any workspace the plan
  covers or to a new project. Adding only fills in what's missing; nothing is renamed or removed
  ([docs/organization.md](docs/organization.md#templates)). Migration 0057.

## 0.1.0 (2026-12-15)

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

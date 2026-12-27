# CLAUDE.md

Open-source customer interview repository (a self-hostable Dovetail alternative).
Product name: Vaundro (picked by the maintainer on 11 Dec 2026). The name appears in
`app/config.py` (`app_name`), `pyproject.toml` and `README.md`.

## Stack

- Python 3.12+, FastAPI, SQLAlchemy 2.0 (sync, psycopg 3), Alembic
- Postgres 15+ (16 in docker-compose). Full-text search uses generated
  `tsvector` columns + GIN indexes; `NULLS NOT DISTINCT` needs 15+.
- Web UI: server-rendered Jinja templates (`app/templates/`), plain forms, one
  script (`app/static/transcript.js`) for turning a text selection into offsets.
  Chosen over an SPA so self-hosting stays one container with no Node build.
- AI: `anthropic` SDK, or OpenAI-compatible / Azure servers over httpx2, behind `app/ai/providers.py`; MCP: FastMCP (`app/mcp_server.py`).
- Hosting target: Hetzner or Railway. Docker image runs `alembic upgrade head` on start.

## Layout

- `app/main.py` app + router wiring, `/healthz`, static files, the same-origin check for
  non-GET requests and security headers
- `app/auth.py` accounts: Argon2id passwords, DB sessions (cookie `vaundro_session`, sha256 stored),
  API tokens (`vd_...`, sha256 stored, scope read|write), roles, invites, login throttle, `check_origin`
- `app/api/deps.py` `current_user`, `get_workspace`/`get_project` (role from the HTTP method),
  `require_role`; `app/api/account.py` `/api/v1/me`
- `app/web_auth.py` + templates `setup/login/signup/invite/account/members.html`; `app/cli.py`
  (`vaundro` admin commands: create-user, reset-password, add-member, create-token, list-users)
- `app/two_factor.py` two-factor sign-in: TOTP (RFC 6238, secret Fernet-encrypted from `SECRET_KEY`, last used
  step stored so a code works once), hashed single-use recovery codes, the log-in challenge (cookie `vaundro_2fa`,
  path /login, 10 min, 5 tries); pages in `app/web_two_factor.py`, the `/login/code` step in `web_auth.py`,
  `vaundro reset-2fa` in the CLI
- `app/social_login.py` (providers) + `app/social_login_web.py` (pages) sign-in with Google, Apple, GitHub (migration 0061
  `user_identities`, found by provider id, never by email). Off per provider until its `*_SIGNIN_*` settings are set.
  Links to an existing account only on a provider-verified address of an account whose own address was checked
  (`User.email_proven`, never `email_confirmed_at` alone: its default is set without any check); new
  accounts only with `ALLOW_SIGNUP` or an invite, via `/signup/continue` (terms box); `users.password_hash` NULL means
  provider-only, and `auth.wrong_password` then wants a provider sign-in from the last 10 minutes (`/auth/{p}/confirm`).
  `/auth/apple/callback` is a cross-site POST, let through `same_origin_writes`. Tests replace `social_login._sender`.
- `app/workspace_rules.py` owners' sign-in rules (`workspaces.require_two_factor`, `workspaces.email_domains`,
  migration 0036; pages in `app/web_workspace_rules.py`, plan feature `workspace_rules`). Access goes through
  `auth.role_in`/`workspace_ids_for`/`workspaces_for`, which treat a required-2FA workspace as closed to a member
  without 2FA (`auth.TwoFactorRequired` sends a browser to /account). `auth.member_role`/`all_workspaces_for` ignore
  the rule: use them only for membership itself, never for access
- `app/api/workspaces.py` workspaces, projects, tags (CRUD, counts), workspace search
- `app/api/projects.py` project, transcripts (paste/upload/batch), highlights, project search, Dovetail import
- `app/services.py` logic shared by the API and the web UI (uploads, highlights, search)
- `app/web.py` + `app/templates/` web UI; `render_body` must emit text nodes that add up to exactly `transcripts.body`
- `app/importers/` parsers: `transcripts.py` (format detection, txt/md/docx recorder layouts, header title/date),
  `vtt.py` (VTT/SRT, unpadded Teams cue times, speaker-on-its-own-line cues), `structured.py` (JSON/CSV transcripts,
  key aliases in `JSON_KEYS`/`CSV_HEADERS`), `dovetail_csv.py` (header aliases in `HEADER_ALIASES`).
  Recorder formats and which are unverified: docs/recorder-formats.md; tests in `tests/test_recorders.py`
- `app/search_web.py` search pages and saved searches (query: `q`, `group`, `only`, `project`, `tag`,
  `participant`, `interview`, `from`, `to`); `app/search_view.py` groups results by interview, project or tag
- `app/textmatch.py` tolerant quote matching (whitespace, case, curly quotes)
- `app/spread.py` evidence spread: highlights · interviews · participants (`by_tag`, `of_query`, `of_highlights`,
  `of_transcripts`, `from_interviews`). Any new place that counts highlights (reports, collections, cross-project
  views) shows these three together from here, so one vocal participant can't look like many.
- `app/reports.py` research reports (findings, evidence for/against, sources; quotes keep a snapshot of the
  highlight), `app/reports_web.py` routes under `/p/{id}/reports` and `/p/{id}/r/{rid}`, `app/report_pdf.py` PDF
  via fpdf2 with fonts in `app/fonts/`, `app/report_md.py` Markdown and the "Copy with source" text
  (`app/static/copy-quote.js`). docs/reports.md. Editing together: forms carry `base_<field>` fingerprints and
  `reports.save`/`edit_finding` merge per field, returning `Conflict`s for a 409 page (migration 0042 `reports.edited`).
  `app/report_templates.py` built-in and own templates (plan feature `report_templates`, Team+; table `report_templates`).
  `app/report_shares.py` + `app/share_web.py` links for people outside the workspace (`/p/{id}/r/{rid}/share`,
  public `/s/{token}`, owner switch `/w/{slug}/settings/report-sharing`; plan feature `report_sharing`, Team+;
  tables `report_shares`, `report_share_views`; `sweep()` stops links when the plan loses it).
  `app/report_branding.py` logo/colour/footer checks and `for_workspace()` (PDF, Markdown, shared page; SVG refused,
  not cleaned), `app/report_review.py` approval before publish/share (`blocked()`, a `before_commit` hook clears an
  approval when the report's content hash changes), `app/report_settings_web.py` owner settings and
  `/p/{id}/r/{rid}/approve|withdraw`. Plan features `report_branding`, `report_approval` (Business); migration 0058
  tables `report_settings`, `report_reviewers`, columns `reports.approved_*`.
- `app/portals.py` + `app/portals_web.py` client portals (master plan step 78, migration 0059 `portals`, `portal_people`,
  `portal_sessions`, `portal_items`, `portal_views`, `comments.portal_id`, inbox kind `client`): owners at
  `/w/{slug}/portals`; clients at `/portal` with their own cookie `vaundro_portal` (path /portal) from an emailed
  one-time link. Portal people are not users, so no workspace route, API or MCP knows them. Reports shown with
  `share_web.report_context` (names hidden); held while `report_review.blocked`; `recycle_bin.put` takes a deleted
  report out first. Client comments are ordinary report comments (`author_name`, `portal_id`). Plan feature
  `client_portals` (Business). docs/client-portals.md.
- `app/roles_web.py` roles (master plan step 74, migration 0060 `project_roles`, `custom_roles`,
  `workspace_members.custom_role_id`): owners' `/p/{id}/roles` (viewer or editor on one project) and
  `/w/{slug}/roles` (Business custom roles from `auth.PERMISSIONS`, given to viewers on Members as `custom:<id>`).
  `auth.project_role` applies them inside `auth.project_workspace_role`, with the request's permission from
  `auth.area_for(path, method)`; a path not mapped there needs a full editor. Plan features `project_permissions`
  (Team+) and `custom_roles` (Business): without them a lowering project role still applies, a raising one and
  custom roles don't. A trigger clears `custom_role_id` when the role isn't viewer. docs/roles.md.
- `app/decisions.py` decision notes (question, outcome, rationale, status, evidence for/against as highlight
  snapshots like report quotes, links to reports/findings, history in `decision_events`; migration 0028),
  `app/decisions_web.py` routes under `/p/{id}/decisions` and `/p/{id}/d/{did}`. Owners, the Implemented status and
  new evidence (highlights added later that share a tag with the evidence) are plan feature `decision_tracking`.
  docs/decisions.md.
- `app/comments.py` comments and replies (one level) on highlights, transcripts, reports and decision notes,
  @mentions (names, emails, the menu; only people who can see the project; a name two people share mentions nobody),
  and the inbox (`notifications`: mention, reply, assigned owner; hidden once the project can't be seen); migration
  0031. `app/comments_web.py` routes `/p/{id}/comments`, `/p/{id}/h/{hid}` (one highlight's page) and `/inbox`.
  Writing is plan feature `comments`. docs/comments.md.
- `app/recycle_bin.py` recycle bin (migration 0034 `bin_items`): deletes still delete, but `recycle_bin.put()` first copies the row and everything Postgres would delete with it (found from the foreign keys, so new tables are covered) and the pointers it empties; restore puts them back and relinks. Use `recycle_bin.put(db, kind, obj, actor=...)` instead of `db.delete()` for projects, transcripts, highlights, tags, reports and decisions. `app/bin_web.py` `/w/{slug}/bin`; API under `/api/v1/workspaces/{id}/bin`. `BIN_DAYS` (0 = off). docs/recycle-bin.md.
- `app/webhooks.py` webhooks (migration 0041 `webhook_endpoints`, `webhook_deliveries`): owners add https addresses (`app/webhooks_web.py`, `/w/{slug}/webhooks`); events `interview.added`, `highlight.tagged`, `report.published` are queued in the same transaction by Session hooks (before_flush/before_commit, skipped when `session.info["no_automation"]`) and sent by a background thread, signed the Standard Webhooks way. Private/internal addresses refused at save and send (`WEBHOOK_ALLOW_PRIVATE_URLS`). Ids and links only; quotes and private projects only when ticked. Tests replace `webhooks._sender`. docs/webhooks.md.
- `app/service_accounts.py` service accounts (migration 0056 `users.service_workspace_id`): users with no password tied to one workspace, editor or viewer only, made-up `@service.invalid` address (mail skips `.invalid`); `auth.start_session`/`user_for_session` refuse them, `auth.add_member` keeps them in their workspace. Owner pages `/w/{slug}/service-accounts` (`app/service_accounts_web.py`): add, role, tokens, revoke, remove. Members page, export, import and deletion counts leave them out of people. Plan feature `service_accounts`.
- `app/org_tokens_web.py` `/org/tokens`: every API token of the members of a Business plan's covered workspaces, revoke logged in each covered workspace the token's account is in; same access as /org (`org.manageable`).
- `app/audit_stream.py` audit streaming: `audit.record` queues each new entry as the `audit.event` webhook for workspaces with an address subscribed to it (account events go to every workspace of the actor). Plan feature `audit_streaming`; no table of its own. docs/webhooks.md.
- `app/automations.py` + `app/automations_web.py` predefined automations (master plan step 70, migration 0050
  `automation_settings`, `automation_runs`, `automation_theme_reviews`): owners' switches at `/w/{slug}/automations`
  for summary on upload (queued, run by a background thread, `AUTOMATIONS_BACKGROUND`; tests call `run_due`),
  suggested tags after transcription (a `tag_suggestion_runs` row with trigger `automation`), urgent tag,
  review task when N interviews share a tag, and report published (inbox `notifications` kinds urgent, published,
  review; email via `notify_email`, setting `email_automation`); the Friday digest only links to the digest
  settings. `on_commit` is called from the webhooks before_commit hook (skipped with `no_automation`); AI ones need
  the workspace's own AI settings. Plan feature `automations` (Team+). docs/automations.md.
- `app/org.py` + `app/org_web.py` organization admin (master plan step 72, migration 0051 `org_admins`): `/org` for
  the payer of a Business subscription and the organization admins they add (others 404); people, roles and open
  invites across `billing.covered_workspace_ids`, add to several workspaces, change a role, remove from all, each
  audited in every workspace touched; `/org/usage` (step 73, `org.usage`): the plan's hours pool per workspace,
  members, API token use and a 6-month history, numbers only. Never reads research. `org.role_change_problem`/`removal_problem` are the
  membership rules the Members page shares. Plan feature `org_admin`. docs/organization.md.
- `app/security_alerts.py` + `app/security_alerts_web.py` security alerts to owners (master plan step 79, migration
  0053 `security_alert_settings`, `security_alerts`, `notifications.alert_id`): session hooks watch new `audit_events`
  and `transcript_views` and raise many views, many exports, new API token, new device (`login.success` `device`),
  two-factor off and outside-domain joins once per window; inbox kind `security` plus email to owners.
  `/w/{slug}/security-alerts` (owners). Plan feature `security_alerts` (Business).
- `app/org_ai.py` organization AI policy (step 79, `org_ai_policies`): allowed providers and server hosts checked in
  `ai/settings.save`, instructions added in `ai/team.system_for`, `usage()` counts AI results per workspace for
  `/org/usage`. Plan feature `ai_governance` (Business). docs/organization.md.
- `app/integrations/` integrations (master plan step 71, plan feature `integrations`, Team+, migration 0055,
  docs/integrations.md), one module per service, owners' page `/w/{slug}/integrations` (`web.py`). `slack.py`:
  Slack incoming webhooks are `webhook_endpoints` rows with `kind='slack'` (the address encrypted in `secret_enc`,
  `url` masked), so they share the webhook outbox; `webhooks.send_one` hands them to `slack.send`; events are the
  webhook ones plus `automation.urgent`/`automation.review` (emitted from app/automations.py). Tests replace
  `slack._sender`. `webhooks.endpoints()` lists only kind 'webhook'.
  `report_schedule.py`: `report_schedules` (one per report, week|month, audience everyone|owners, `stopped_by`
  from the email's stop link `report-<id hex>` in app/notify_email.py), hourly thread like scheduled_exports.
  `notion.py`: token in `integration_settings` (service 'notion', `secret_enc`), report Markdown turned into Notion
  blocks, `POST /p/{pid}/r/{rid}/notion` (owners). Tests replace `notion._sender`.
  `drive.py`: Google Drive import, off unless GOOGLE_CLIENT_ID/SECRET; OAuth code flow, access token only in the
  encrypted `vaundro_gdrive` cookie; files go through `web._import_items` like an upload. Tests replace `drive._sender`.
- `app/org_templates.py` organization templates (master plan step 76, migration 0057 `org_templates`, routes in
  `app/org_web.py` under `/org/templates` and `/org/{sub}/templates`): saves a covered workspace's workspace-wide tags,
  own question templates and workspace-wide report templates as JSON (saver must be a member; project tags and
  project-only report templates never taken); applying adds only what's missing (case-insensitive names) to a covered
  workspace or a new project in it, audited there. Not exported (organization-level). Plan feature `org_templates`.
- `app/tag_rules.py` tagging rules (`tag_rules` table): phrases that tag new highlights (and, when ticked, make highlights from new interviews' sentences), run from the webhooks before_flush hook, no AI. `app/tag_rules_web.py` `/w/{slug}/tag-rules` with preview and apply-to-existing. Both are Team plan features (`webhooks`, `tagging_rules`). `reports.published_at` (set with plain SQL, not a version) is the report publish mark. docs/tag-rules.md.
- `app/redaction.py` sensitive information redaction (master plan step 68): pattern detection (emails, phones, addresses, names, card/IBAN/account/SSN numbers, own terms), preview then confirm, and `run()` replaces the confirmed values in the interview and its copies (highlights, `transcript_versions` snapshots, report quotes/decision evidence and their versions, AI results, cross answers, evidence checks, bin items, stored webhook deliveries). Never call it anonymization. `app/redaction_web.py` `/p/{pid}/t/{tid}/redact`, `/w/{slug}/redaction` (`redaction_rules` table, migration 0045) and the API. Plan features `redaction_terms` (Team) and `redaction_rules` (Business). docs/redaction.md.
- `app/versions.py` version history for reports, decision notes, interviews and tags (migrations 0034 `report_versions`, `decision_versions`; 0043 `transcript_versions`, `tag_versions`), saved by session hooks on commit (actor from `db.info["actor_id"]`, set by `web_user` and `current_user`); `app/history_web.py` `/p/{id}/r|d|t/{id}/history` and `/w/{slug}/tags/{id}/history`. Restoring an interview moves highlights and AI citations onto the restored text (or unpins / marks them changed); restoring a tag changes tagging only in projects the person can see. Plan feature `version_history` (Team+); versions are saved on every plan. Changes made with plain SQL must call `versions.touch()`.
- `app/scheduled_exports.py` weekly or monthly workspace exports (migration 0043 `export_schedules`, `scheduled_exports`, `export_emails`), made by a background thread at 03:00 UTC, the newest 4 kept in Postgres; owners only (`/w/{slug}/exports`, `GET|PUT /api/v1/workspaces/{id}/export-schedule`); the email is a link, never content. Plan feature `scheduled_exports` (Team+).
- `app/retention.py` + `app/retention_web.py` retention rules (master plan step 75, migration 0054 `retention_rules`, `retention_notices`, `transcripts.archived_at`): owners' rule at `/w/{slug}/retention` (months + archive|delete); `plan()` is both the preview and the run; archived interviews are read-only (a before_flush guard raises 409; redaction and import set `session.info["archive_edit_ok"]`) and left out of the project list, API list and search; delete warns owners 7 days ahead, then `recycle_bin.put()`; daily background thread with an advisory lock; plan feature `retention` (Business), nothing runs without it. docs/retention.md.
- `app/ai/tag_suggest.py` + `app/tag_suggest_web.py` suggested tags (`tag_suggestions`, `tag_suggestion_runs`, `workspaces.ai_tag_suggestions`, migration 0046, master plan step 63): the AI proposes existing tags for passages or highlights of one interview (quotes checked with `_locate`, unknown tag ids dropped); an editor accepts (tag goes on the highlight, made with source `suggested` if needed) or rejects (never suggested again). Panel `#suggestions` on the transcript page, review page `/p/{id}/suggestions`, owner switch `/w/{slug}/tag-suggestions` that queues a run per new interview from the webhooks before_flush hook (background thread, `TAG_SUGGESTIONS_BACKGROUND`; tests call `run_due`). All plans; workspace's own AI key. docs/tag-suggestions.md.
- `app/imports.py` + `app/imports_web.py` duplicate-safe imports (migration 0047 `import_batches`, `import_staged_files`; `transcripts.body_hash` generated, `import_batch_id` on transcripts, highlights, tags): every upload-batch, web upload/paste and Dovetail CSV import is one batch with a JSON report (imported, skipped duplicates, failed and why, unmatched highlights). Duplicates (same text, spaces/case evened out) are held back on a preview page (`/p/{id}/imports/{bid}`, files staged ≤24 h) until "Add anyway"; API single upload/paste answer 409 unless `allow_duplicate`. Undo bins the batch's interviews, highlights and unused new tags (`recycle_bin.put`). docs/imports.md.
- `app/meaning.py` + `app/meaning_web.py` search by meaning (migration 0049, master plan step 64): `workspaces.meaning_search` built_in | own_key | off and `meaning_model`; tables `meaning_items` (one per transcript or highlight, with the model) and `meaning_vectors` (untyped pgvector `vector`, one per passage), made only when Postgres has pgvector (`vaundro meaning setup` later); triggers delete a transcript's or highlight's items when its body, text or note changes. Built-in model bge-small-en-v1.5 via fastembed (the `meaning` extra, in the Docker image unless MEANING=false); own key: the workspace's OpenAI-compatible/Azure provider's `/embeddings`. Background indexer thread (`MEANING_BACKGROUND`; tests call `index_workspace` with `meaning.set_embedder_override(lambda db, ws: meaning.Fake())`). Search page `by=meaning` → `search_view.search_meaning`; API `by=meaning`; owner setting `/w/{slug}/meaning-search`; `/healthz/meaning`. Real-model test tests/test_meaning_real.py (VAUNDRO_MEANING_REAL=1, run in the tests workflow). docs/search-by-meaning.md.
- `app/research_collections.py` + `app/collections_web.py` collections (`collections`, `collection_items`, migration 0044): shared sets of highlights across projects, `/w/{slug}/collections`, "Add to collection" boxes (`_collect.html`, `collections_web.picker`) and `/api/v1/workspaces/{id}/collections`. Hidden private-project highlights are left out of every view and count. Plan feature `collections` (Team+); taking out and deleting always allowed. docs/collections.md.
- `app/ai/team.py` + `app/ai_team_web.py` (migration 0044): `team.system_for` adds the workspace's AI instructions (`ai_instructions`, owners) to every AI system prompt; question templates (`ai_question_templates`, built-in `BUILT_IN` on all plans) fill `?q=` on the AI and ask pages; `/w/{slug}/ai-history` lists answers by who asked (`ai_results.asked_by` from `db.info["actor_id"]`). Plan features `ai_instructions`, `question_templates`, `ai_history` (Team+). docs/team-ai.md.
- `app/notify_email.py` emails an inbox item (`comments._notify` calls `on_notification`) when the person wants that
  kind (`notification_prefs`, default on), their address is confirmed, and they had no email about the same
  discussion in 15 minutes (`notifications.emailed_at`). No comment text or quotes unless the workspace's
  `workspace_email_settings.email_quotes`. Every optional email ends with `footer()`: settings link, a signed stop
  link (HMAC of a per-person `email_key`) and List-Unsubscribe headers. `app/digest.py` the research digest (plan
  feature `digest`): owners set it in `workspace_email_settings`; an hourly thread sends due digests, claiming
  `last_sent_on` with an UPDATE and one `digest_sends` row per person and day. Pages in `app/email_web.py`
  (`/account/email`, `/email/stop/{token}`, which skips the same-origin check for one-click unsubscribe,
  `/w/{slug}/email-settings`, `/w/{slug}/digest/preview`). Migration 0035. docs/notifications.md.
- `app/ai/` AI analysis: `providers.py` (AIProvider protocol, AnthropicProvider, FakeProvider for tests,
  `get_provider`: a workspace's own settings (key, or an `openai`/`azure` server URL) win and then use only the
  workspace's key; otherwise env `AI_*` with `AI_API_KEY` > `ANTHROPIC_API_KEY`/`OPENAI_API_KEY`/`AZURE_OPENAI_API_KEY`),
  `openai_compat.py` (OpenAICompatProvider for any OpenAI-compatible server, AzureOpenAIProvider; httpx2, structured
  output steps down json_schema > json_object > prompt; answers checked with `check_schema`), `endpoints.py` (base URL
  parsing, the private-address guard for workspace URLs on hosted instances), `analysis.py`
  (themes, summaries, Q&A; prompts number items [H1]/[P1] and quotes are verified with `textmatch`),
  `keys.py` (Fernet encryption from `SECRET_KEY`), `settings.py`. Routes in `app/api/ai.py` and `app/web.py`.
  `cross.py` questions across projects (plan feature `cross_project_ai`): only projects the asker can see, at
  least two; answers in `cross_answers` (migration 0030; a trigger deletes answers when one of their projects is
  deleted) and shown only to people who can see every project they read. Routes in `app/cross_web.py`
  (`/w/{slug}/ask`, `/api/v1/workspaces/{id}/ai/ask` and `/ai/answers`).
  `evidence.py` evidence checks (plan feature `evidence_ai`): a claim or a decision note weighed against the
  chosen projects, reusing `cross.py`'s material, `Checker` and privacy rules; per-interview counts keep
  explicit, inferred, both-ways and not-discussed apart (never percentages); a contradiction is kept only if
  both quotes are found. Saved in `evidence_checks` (migration 0032). Routes in `app/evidence_web.py`
  (`/w/{slug}/evidence`, `/api/v1/workspaces/{id}/ai/evidence`); decision notes link in via `#weigh`.
- `app/audit.py` audit log: `record()` adds an `audit_events` row in the caller's transaction (sign-ins, account,
  token, member/invite/role, AI key changes, deletions; never secrets). Owners read it at `/w/{slug}/audit` and
  `GET /api/v1/workspaces/{id}/audit`; `vaundro audit` for the server. New owner/admin actions must call it.
- `app/transcription/` speech-to-text on the server (TRANSCRIBE=off|worker|app, docs/transcription.md):
  `models.py` model files (pinned SHA-256, downloaded once), `engine.py` audio -> speaker turns -> words
  (sherpa-onnx, imported lazily: the base install has no speech libraries), `jobs.py` Postgres queue + worker
  (recording kept in `transcription_audio` only until its job ends), `build.py` parts -> body/segments
  (segments carry `parts` with times, confidence, unsure words, flags), `correct.py` line edits and speaker
  renames that carry highlight offsets along, `routes.py` pages + API, `qc.py` word error rate.
  `tests/test_transcription_quality.py` is the accuracy gate (CI sets VAUNDRO_REQUIRE_QC=1); a drop below its
  limits fails the build. Don't loosen the limits to get green; find what got worse.
- `app/access_log.py` transcript access log: `record_view()` adds a `transcript_views` row whenever a transcript's
  full text is opened (web page, `GET .../transcripts/{id}`, MCP `get_transcript`, export). Owners read it at
  `/w/{slug}/access` and `GET /api/v1/workspaces/{id}/access-log`. New routes that return a transcript's body must call it.
- `app/railway_audit.py` copies Railway's audit log (dashboard server/DB access, deploys) via the GraphQL API into
  `railway_audit_events` (migration 0007, append-only like `audit_events`) every 6h when `RAILWAY_AUDIT_TOKEN` is set;
  background thread started in `main.lifespan`, pg advisory lock, runs in `railway_audit_runs`. Tests fake the HTTP call.
- `app/error_reports.py` Sentry error reports, only when `SENTRY_DSN` is set (sentry-sdk imported lazily; init in `main.py` and the
  transcribe worker in `cli.py`). `scrub()` rebuilds each event from a whitelist and `clean_text()` strips emails, IPs, quoted
  text, numbers and tokens; never add request bodies, headers, cookies, user, local variables or interview text. docs/error-reports.md.
- `app/backups.py` nightly `pg_dump` encrypted with age to R2/S3, plus an encrypted manifest (row counts and
  checksums per table from the same snapshot), read back after upload; `health()` feeds `app/alerts.py`.
  `app/backup_store.py` (S3 signing) and `app/restore.py` (`python3 -m app.restore`: restore into an empty DB and
  compare with the manifest) are standard library only and Python 3.9 safe: they run on the operator's computer
  without Vaundro installed. Keep them that way (tests/test_backup_restore.py checks).
- `app/ops_responses.py` automatic ops responses (master plan step 31, docs/alerts.md#automatic-responses): extra
  alert checks run by `alerts.check` (recordings failed after a retry, a stuck queue, email failures/bounces/spam
  reports, transcription and email spikes against the 7 days before) and Resend's webhook `/hooks/resend` (Svix
  signature, `RESEND_WEBHOOK_SECRET`; reads only the event type), and `remind_support` (one email to the operators per
  support deadline, `ALERT_SUPPORT_HOURS` before it; claimed with `support.mark_reminded`). The worker retries a crash that isn't about the
  file once (`transcription_jobs.retried_at`), and marks a failure that is the server's `server_fault`
  (migration 0038). `mail.deliver` counts every send by the hour in `mail_counts` (counts only, never an address).
- `app/ops.py` operator dashboard data (revenue from list prices, customers, usage, onboarding, server health), `app/ops_web.py` `/ops` (404 unless the account is in `OPERATOR_EMAILS`; also needs two-factor on; never in the demo; each visit audited), templates `ops.html`/`ops_2fa.html`, docs/admin-dashboard.md. Account details, counts and sizes only: never read or show project, transcript, highlight, tag, report or AI text there. Restore drills are recorded in `restore_drills` (migration 0028) from the page or `vaundro backup drill-done`.
- Help and support (master plan steps 37/37a): `app/help.py` explanations for AI and transcription errors (`AIError(help=...)`, shown under the notice and at `/help`), `app/support.py` + `app/support_web.py` support requests (`/support`, operator queue `/ops/support`, templates; migration 0040). Requests hold only what the customer writes; emails carry links, never the words. docs/support.md.
- Account center (master plan step 36): `/account` (profile, tokens, password, 2FA, sessions, "Workspaces, plans
  and billing" hub linking each workspace's plan change, card, payments, cancel, usage, members, export, recycle
  bin and deletion by role, delete account); `app/billing/plan_change.py` + `/w/{slug}/billing/plan` in-app plan
  change for the payer (`polar.change_plan`, PATCH `product_id`, lists what the new plan changes first; then
  `match_launch_discount`); `app/account_web.py` `/w/{slug}/usage` for every member (hours, held
  recordings, editors/viewers, API limit; owners also see content counts; numbers only, never interview text);
  Billing's cancel/undo (`polar.set_cancel`, PATCH, never revokes), payments from `order.*` webhooks
  (`billing_orders`, migration 0037, amounts and dates only) and invoices (`polar.invoice_url`, payer only);
  `app/invite_mail.py` invitation emails.
- Keyboard shortcuts (master plan step 46, all plans): the list is `app/shortcuts.py`, shown by `_shortcuts.html` in the
  `?` sheet (base.html, signed-in pages) and on /help#shortcuts; `app/static/shortcuts.js` does them. Single keys or
  g-then-a-key only, never in fields, menus or open dialogs, off switch in localStorage. A new key goes in both files
  (tests/test_shortcuts.py checks they agree; tests/browser/test_browser_shortcuts.py presses them). docs/keyboard-shortcuts.md.
- `app/export.py` workspace export zip (owners; `/w/{slug}/export`, `GET /api/v1/workspaces/{id}/export`)
  Format 2 with `manifest.json` checksums; secrets never exported; every table is either exported or listed in
  `export.NOT_EXPORTED` (a test checks). `app/workspace_import.py` loads an export into an EMPTY workspace
  (`/w/{slug}/import`, `POST /api/v1/workspaces/{id}/import?dry_run=`): validates everything first, writes in one
  savepoint, keeps ids that are free and remaps the rest (also inside JSON blobs), adds members only on request.
  When you add a table or a column that holds research, add it to both files (docs/export-import.md).
  Comments by people not on the new server keep `comments.author_name` (migration 0033).
- `app/deletion.py` workspace deletion (DB cascade) and account deletion (only-member workspaces go with it;
  only owner of a shared workspace blocks it). Pages: `/w/{slug}/settings`, `/account#delete`
- `app/mcp_server.py` read-only MCP tools (`python -m app.mcp_server`, or `vaundro-mcp`; `--http` for HTTP)
- `app/demo_mode.py` public demo (`DEMO_MODE=true`): per-visitor throwaway account + copy of
  `examples/demo-workspace/*/project.json` (transcripts, highlights CSV, prepared AI results), `ScriptedProvider`
  instead of any real AI provider, `BLOCKED` routes (checked in `main.same_origin_writes`), cleanup thread,
  no IPs in logs. Templates get `demo`; hide forms for blocked routes behind `{% if not demo %}`.
- `app/demo.py` loads `examples/sample-interviews/` (`python -m app.demo`); safe to rerun (reuses the project, skips loaded files)
- `app/models.py` ORM; `migrations/versions/` is the schema source of truth
  (plain SQL via `op.execute`; add new numbered revisions, never edit 0001 after release)
- `tests/` run against a real Postgres: set `TEST_DATABASE_URL` (the suite wipes that DB)
- `tests/test_journeys.py`: the 11 end-to-end journeys (spec G), through TestClient; `tests/browser/`: the same
  journeys in Chromium (Playwright, live server in-process), run by `.github/workflows/browser.yml`; they skip
  where Playwright or Chromium is missing. The manual `staging-e2e.yml` workflow runs the single-account
  journeys against `VAUNDRO_E2E_BASE_URL` (docs/releases.md). A feature a journey needs that isn't built yet is a skip with the reason.

## Branches and deploys (docs/releases.md)

- `main` deploys the demo, the private staging copy (Railway service `staging`, `STAGING=true`, its own
  database, Polar sandbox) and vaundro.com. `live` deploys app.vaundro.com (service `vaundro`) and the
  transcription worker (service `transcribe`, same database as the app, so it must match the app's migrations).
- Release = fast-forward `live` to a tested commit on `main`: `python3 scripts/release_app.py` (refuses
  anything else). No separate sign-off: release once tests and the staging checks pass. Never commit
  to, force-push or delete `live`. Hotfix: PR into `live`, then merge
  `live` into `main` with a merge commit.
- A Railway rollback can't cross a migration (older code won't start on a newer schema): fix forward.
- Staging email goes only to `MAIL_ONLY_TO`; staging refuses `POLAR_SERVER=production`.

## Data model

workspaces → projects → transcripts → highlights; tags belong to a workspace
(`project_id` NULL = workspace tag, set = project tag); `highlight_tags` links them.
Highlights store character offsets into `transcripts.body`; `transcript_id` and
offsets may be NULL for imported quotes that have no position (Dovetail CSV).
`transcripts.segments` keeps VTT cues `{start_ms, end_ms, speaker, text, offset, length}`.
`workspace_ai_settings` (one row per workspace, key encrypted; `base_url`/`api_version` from 0010) and `ai_results` (themes / summary /
answer JSON, kept so viewing again costs nothing) come from migration 0003.
Migration 0004: `users`, `workspace_members` (role owner|editor|viewer), `user_sessions`,
`api_tokens`, `workspace_invites`.
Migration 0005: `audit_events` (no FKs, so entries outlive what they describe; triggers refuse UPDATE,
TRUNCATE and DELETE of rows under a year old).
Migration 0006: `transcript_views` (same guard, no FKs). Migration 0007: `railway_audit_events` (same guard) and
`railway_audit_runs`. `vaundro prune-logs` deletes rows past a year (runs past 90 days).
Migration 0011: `transcripts.recording_url`, a link to the team's own copy of the recording (http/https only,
checked in `app/recording.py` and by a CHECK constraint). `play_link` turns it and a highlight's `start_ms` into
"Play at 12:34" (start time for YouTube, Vimeo, Loom and media files; the time shown for other hosts).
Migration 0025: `workspace_onboarding`, the time each workspace first reached each getting-started step, written by
triggers on insert into projects/transcripts/highlights/ai_results (`app/onboarding.py`, `vaundro onboarding`).
Migration 0048 adds `first_own_transcript_at` (a trigger that skips rows inserted inside `onboarding.loading_sample`,
the sample project button) and `first_paid_at` (`onboarding.note_paid`, from Polar's paid orders). `app/funnel.py`
turns them, with the site's `site_visit`/`trial_cta` counts (`POST /e`, which the hosted app also takes, site events
only), into the Conversion section of `/ops`. Counts only: never read project, file or interview text there.
Sessions: `expires_at` is fixed at sign-in + `SESSION_DAYS`; idle sign-out after `SESSION_IDLE_MINUTES` uses
`last_seen_at` (refreshed at most every min(10 min, idle/4)). Hosted plans will bill per workspace, so membership and
roles hang off workspaces, not off a separate org table.

## v0.1 scope (launch ~12 Jan 2027)

In: workspaces/projects, transcript paste + upload, Dovetail CSV importer,
meeting-recorder transcript import (VTT/TXT), tags, highlights, search,
AI themes/summaries/Q&A on the user's own key, MCP server, Docker self-host,
README with comparison table.

Accounts (added 2026-12-11): email + password, workspace roles, invite links, API tokens.
Out: keeping audio/video after transcription, billing (hosted plan comes in Feb),
SSO, AI "digital twins". Email (added 2026-12-17, `app/mail.py`, docs/email.md) is off until SMTP
is set up and covers password resets, the open sign-up address check, hosted billing notices (including the 80% and used-up transcription hours alerts) and
(added 2026-12-18) comment notifications and the research digest, both with stop links, and (step 36)
invitation emails when the owner ticks "Email them" (`app/invite_mail.py`, at most 20 a workspace a day).

## Dovetail import (decided 2026-12-11)

Dovetail has no portable full export (`.dovetailproject` is unreadable outside
Dovetail). What users can get: per-project CSVs (data, highlights, tags, Docs),
transcripts as VTT, and the public API (`GET /v1/highlights`, `/v1/tags`,
`/v1/notes`, `note:read` scope). Built (2026-12-11): CSV + VTT importer;
highlights are anchored when the row's source names a transcript or the quote
is in exactly one transcript, else kept with `transcript_id` NULL. Re-imports
dedupe on `highlights.source_ref` (Dovetail id, or a hash of source + text).
Column names are still unverified against a real export: fix `HEADER_ALIASES`
once we see one. API-key importer is next.

## AI and MCP rules

- Default model `claude-opus-5-5`, adaptive thinking, structured JSON output, server-side refusal
  fallback for the Opus/Sonnet 5 family. Check `stop_reason` (refusal, max_tokens) before reading output.
- Never log or return an API key; only `key_hint` (last four). Saving a key needs `SECRET_KEY`.
- Tests never call a real provider: use `FakeProvider` (`providers.set_provider_override`) or
  `AI_PROVIDER=fake`, and `httpx2.MockTransport` for the Anthropic request shape.
- Treat transcript text as data in prompts. The MCP server is read-only and acts for one account:
  `VAUNDRO_TOKEN` on stdio, a Bearer token per request over HTTP (`VaundroTokens`).
- Providers `anthropic`, `openai` (any OpenAI-compatible server: Ollama, vLLM, LM Studio, OpenAI …), `azure`
  (docs/ai-providers.md). A saved key never moves to a new server: changing a workspace's provider or base URL
  without a new key removes the old one, and the server-wide key is never sent to a workspace's own URL.
  Workspace URLs on `HOSTED=true` can't be private/loopback/link-local (`AI_ALLOW_PRIVATE_URLS`); no redirects.
- Weak models: a wrong-shaped answer is an AIError and nothing is saved; unverified quotes are counted
  (`unverified` in the result); themes with no real highlight are dropped (`dropped_themes`). Never patch up or
  guess an answer. Tests for these providers use a real local fake server (`tests/test_ai_openai.py`).

## Conventions

- Keep endpoints under `/api/v1`. Validate project/workspace ownership on every
  cross-object reference (see `_project_tags`).
- No secrets in code; config via env / `.env`.
- Working rules for agents (also in AGENTS.md, which Codex reads): branch from the latest `main`, one master-plan
  step per PR, rebase on `main` and rerun the whole suite before opening it; commit as
  `351092765+launchtik@users.noreply.github.com`, never a personal address; English only (no Korean text, except the Korean legal drafts in `docs/legal/`);
  never push to `live` (releasing is `scripts/release_app.py`, only when the maintainer asks); a new migration
  takes the next free number after rebasing, so `alembic heads` shows one head. Briefs for the remaining steps:
  `docs/agent-briefs/`.
- Before calling something done: `pytest` passes against Postgres
  (`tests/test_e2e_sample_set.py` runs the whole sample set through the API and UI;
  `tests/test_e2e_ai_mcp.py` runs AI analysis and the MCP tools on it).
## Access rules (every new route must follow them)

- Web routes take `user: User = WebUser` and load objects with `_ws(request, db, slug, need)` or
  `_project(request, db, id, need)` (which applies project roles and custom roles, step 74: a new project route's
  first path part must be in `auth._AREAS` for custom roles to reach it). API routes use `WorkspaceDep`/`ProjectDep` (GET needs viewer,
  writes need editor) or `require_role(request, "owner")`. MCP tools filter by `_allowed(db)`.
- Not a member → 404 (do not reveal that it exists); member with too low a role → 403.
- Only owners: members, invites, the workspace AI key. A read token can never write.
- Browser posts must come from this site (Origin/Referer = Host or `BASE_URL`); Bearer requests skip
  that check. Tests send `origin: http://testserver` (see `tests/conftest.py`).
- Templates get `role`, `can_edit`, `is_owner`; hide edit controls for viewers, but the route check is
  what protects the data.
- Login throttle is in memory, per process: fine for one container; move it to Postgres if we ever run
  several workers.

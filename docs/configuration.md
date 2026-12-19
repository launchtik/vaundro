# Configuration

Every setting is an environment variable. With Docker Compose, put them in the `.env` file
next to `docker-compose.yml` and run `docker compose up -d` again; every line in `.env` reaches
the app and the transcription worker. Without Docker, set them in the environment or in a
`.env` file in the directory you start Vaundro from. Blank values count as unset.

Only `SECRET_KEY` matters on day one. Everything else has a working default.

`tests/test_docs.py` checks that every setting in `app/config.py` is listed here, so a new
setting can't be added without documenting it.

## Basics

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://app:app@localhost:5432/app` | Postgres 15 or newer. `postgres://` and `postgresql://` addresses from hosts such as Railway are accepted as they are. Docker Compose sets this for you |
| `SECRET_KEY` | none | Encrypts the AI keys workspaces save and the secrets behind two-factor sign-in. Without it, workspaces can't save keys and nobody can turn on two-factor sign-in. Make one with `openssl rand -hex 32`, keep a copy with your backups, and never change it: a new one makes saved keys unreadable and locks out everyone who uses two-factor sign-in until you run `vaundro reset-2fa` for them |
| `APP_NAME` | `Vaundro` | Name shown in the page titles |

## Accounts and sign-in

| Variable | Default | Meaning |
|---|---|---|
| `SETUP_TOKEN` | none | If set, `/setup` asks for it before creating the first account. Set it when the server is reachable by others before you've made your account |
| `ALLOW_SIGNUP` | `false` | `true` lets anyone create an account without an invite (they start with no workspaces) |
| `BASE_URL` | taken from the request | Public address, such as `https://research.example.com`. Used in invite links and to check that form posts come from your own site. Set it behind a proxy |
| `COOKIE_SECURE` | automatic | Forces the session cookie's Secure flag on or off. Automatic means on when the page was served over HTTPS |
| `SESSION_DAYS` | `30` | Longest a sign-in lasts, counted from signing in |
| `SESSION_IDLE_MINUTES` | `120` | Sign out after this long without any request (`0` turns idle sign-out off) |
| `BIN_DAYS` | `30` | How long deleted projects, interviews, highlights, tags, reports and decision notes stay in the recycle bin before they are deleted for good (`0` deletes straight away, with no bin). See [recycle-bin.md](recycle-bin.md) |

These are read by the web server or Docker Compose, not by Vaundro itself:

| Variable | Default | Meaning |
|---|---|---|
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Proxies whose `X-Forwarded-Proto` and `X-Forwarded-For` headers are trusted. Behind a proxy that handles HTTPS, set its address, or `*` if only the proxy can reach the app. Needed for correct IP addresses in the logs and for HTTPS-only headers |
| `CLIENT_IP_HEADER` | `auto` | Header that holds the visitor's address, for a proxy that **overwrites** it on every request. `auto` uses `X-Real-IP` on Railway (its edge replaces any copy a visitor sends) and the connection's address elsewhere; `none` always uses the connection's address. Used for sign-in throttling, the demo start limit and the logs. Never name a header that visitors can reach the app without, or they could write any address |
| `BIND_ADDRESS` | `0.0.0.0` | Docker Compose only: the host address port 8000 is published on. Use `127.0.0.1` when the proxy runs on the same machine |

## AI

Details and examples: [ai-providers.md](ai-providers.md) and [local-ai.md](local-ai.md).
Workspaces can also set their own provider and key under **AI settings**; theirs win.

| Variable | Default | Meaning |
|---|---|---|
| `AI_PROVIDER` | `anthropic` | `anthropic`, `openai` (any OpenAI-compatible server, local or hosted), `azure`, or `fake` (offline answers for tests) |
| `AI_API_KEY` | none | Key for the whole server. If unset, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `AZURE_OPENAI_API_KEY` is used, matching the provider |
| `AI_MODEL` | `claude-opus-5-5` for `anthropic` | Model name; for `azure`, the deployment name. Required for `openai` and `azure` |
| `AI_BASE_URL` | none | `openai`: the server's address, such as `http://localhost:11434/v1` (empty means `https://api.openai.com/v1`). `azure`: the resource endpoint |
| `AI_API_VERSION` | none | `azure` only, for the older `/openai/deployments/...` addresses |
| `AI_TIMEOUT_SECONDS` | `600` | How long to wait for one answer from an `openai` or `azure` server |
| `AI_ALLOW_PRIVATE_URLS` | yes when self-hosted, no when `HOSTED=true` | Whether a workspace may point AI at a private or local address |
| `AI_EFFORT` | `medium` | `anthropic` only: `low`, `medium`, `high`, `xhigh` or `max` |
| `AI_MAX_INPUT_CHARS` | `400000` | Most interview text sent in one request. Lower it for local models with a small context window |

## Webhooks

See [Webhooks](webhooks.md).

| Setting | Default | What it does |
| --- | --- | --- |
| `WEBHOOK_ALLOW_PRIVATE_URLS` | `false` | Let owners send webhooks to private or local addresses, and over plain `http://`. For tools on the server's own network |
| `WEBHOOKS_BACKGROUND` | `true` | Send webhook messages from the app. Leave it on; the tests turn it off |
| `AUTOMATIONS_BACKGROUND` | `true` | Do the AI work automations queue (summary on upload) from the app ([automations.md](automations.md)). Leave it on; the tests turn it off |
| `TAG_SUGGESTIONS_BACKGROUND` | `true` | Make AI tag suggestions for new interviews, where an owner turned them on ([tag-suggestions.md](tag-suggestions.md)). Leave it on; the tests turn it off |
| `MEANING_SEARCH` | `true` | Search by meaning on this server ([search-by-meaning.md](search-by-meaning.md)); needs pgvector in Postgres |
| `MEANING_MODEL_DIR` | `/models/meaning` | Where the built-in search model (bge-small-en-v1.5) is kept |
| `MEANING_THREADS` | `2` | CPU threads for the built-in search model |
| `MEANING_BACKGROUND` | `true` | Prepare interviews for search by meaning in the background. Leave it on; the tests turn it off |

## Sign-in with Google, Apple and GitHub

Off by default: a server with none of these set shows the email and password form as before. Each button shows
only when all of its provider's settings are set, and `SECRET_KEY` too. Never in the demo. The log-in page then
shows Continue with Google, Apple and GitHub (in that order), and "Sign in with email" opens the usual form.

| Setting | Default | What it does |
| --- | --- | --- |
| `GOOGLE_SIGNIN_CLIENT_ID` | none | Client ID of a Google Cloud OAuth client (type "Web application"). Keep it separate from Drive's `GOOGLE_CLIENT_ID`: sign-in asks only for `openid email profile` |
| `GOOGLE_SIGNIN_CLIENT_SECRET` | none | That client's secret |
| `APPLE_SIGNIN_CLIENT_ID` | none | The Services ID (for example `com.example.vaundro.signin`) |
| `APPLE_SIGNIN_TEAM_ID` | none | Your Apple Developer Team ID (10 characters) |
| `APPLE_SIGNIN_KEY_ID` | none | The Key ID of a "Sign in with Apple" key |
| `APPLE_SIGNIN_PRIVATE_KEY` | none | The text of that key's `.p8` file. In one line, write each line break as `\n` |
| `GITHUB_SIGNIN_CLIENT_ID` | none | Client ID of a GitHub OAuth app |
| `GITHUB_SIGNIN_CLIENT_SECRET` | none | That app's client secret |

Callback URLs, with `BASE_URL` in front (for example `https://research.example.com/auth/google/callback`):

| Provider | Callback URL |
| --- | --- |
| Google | `<BASE_URL>/auth/google/callback` |
| Apple | `<BASE_URL>/auth/apple/callback` (Apple needs https and a real domain, not localhost) |
| GitHub | `<BASE_URL>/auth/github/callback` |

Setting each one up:

- **Google**: Google Cloud console → APIs & Services → OAuth consent screen (External, app name, support email,
  your domain under Authorized domains, scopes `openid`, `email`, `profile` only; these need no Google review) →
  Credentials → Create credentials → OAuth client ID → Web application → add the callback URL under
  Authorized redirect URIs. Publish the consent screen ("In production") so people outside your test users can sign in.
- **Apple** (needs a paid Apple Developer Program membership): Certificates, Identifiers & Profiles →
  Identifiers → an App ID with "Sign in with Apple" ticked → Identifiers → Services IDs → a new Services ID (this
  is `APPLE_SIGNIN_CLIENT_ID`) with "Sign in with Apple" ticked → Configure: the App ID as primary, your domain
  under Domains and Subdomains, the callback URL under Return URLs → Keys → a new key with "Sign in with Apple"
  for that App ID → download the `.p8` (once only) and note its Key ID. Your Team ID is at the top right of the
  developer site. If people may use Apple's "Hide My Email", register your sending domain under
  Services → Sign in with Apple for Email Communication, or email to their relay address won't arrive.
- **GitHub**: Settings → Developer settings → OAuth Apps → New OAuth App (not a GitHub App): homepage `BASE_URL`,
  Authorization callback URL as above → Generate a new client secret. For an organization, make it under the
  organization's settings instead.

How accounts are matched:

- A provider account is remembered by the provider's own id, so a later change of address there doesn't matter.
- The first time, it is linked to an existing account with the same email address only when the provider says the
  address is verified (for GitHub: the verified primary address), and only if that account has finished its own
  email check. Otherwise nothing is linked and the person is told why. The owner of the account gets an email.
- A new address makes a new account only where sign-up is open (`ALLOW_SIGNUP=true`) or the person came from an
  invite link (an invite for one address needs that address). They see a short page with their name and, when
  `TERMS_URL` and `TERMS_VERSION` are set, the terms box. Such an account has no password until they set one.
- Two-factor sign-in still asks for its code after a provider sign-in.
- On the account page, under Sign-in methods, people link another provider (their password first) and unlink one.
  The last way in can't be unlinked. An account without a password confirms changes by signing in with its
  provider again (good for ten minutes) instead of typing a password, and can set a password from an emailed link.
- Every link, unlink and sign-in is in the audit log (`account.sign_in_linked`, `account.sign_in_unlinked`,
  `login.success` with `via`).

## Google Drive import

See [Integrations](integrations.md#google-drive-import). Off unless both are set (and `SECRET_KEY`).

| Setting | Default | What it does |
| --- | --- | --- |
| `GOOGLE_CLIENT_ID` | none | Client ID of a Google Cloud OAuth client (type "Web application") |
| `GOOGLE_CLIENT_SECRET` | none | That client's secret |

## Transcription

Details: [transcription.md](transcription.md).

| Variable | Default | Meaning |
|---|---|---|
| `TRANSCRIBE` | `off` | `off`, `worker` (a separate `vaundro transcribe worker` process does the work; recommended) or `app` (the web app does it in the background) |
| `TRANSCRIBE_MODEL` | `whisper-turbo` | `whisper-turbo` (99 languages), `parakeet-v3` (25 European languages, faster) or `whisper-small` |
| `TRANSCRIBE_MODEL_DIR` | `/models` | Where the model files are downloaded, once |
| `TRANSCRIBE_THREADS` | `2` | Processor threads for one transcription |
| `TRANSCRIBE_SPEAKERS` | `true` | Tell speakers apart ("Speaker 1", "Speaker 2") |
| `TRANSCRIBE_MAX_MINUTES` | `120` | Longest recording accepted |
| `TRANSCRIBE_MAX_UPLOAD_MB` | `500` (`100` when `HOSTED` is on) | Largest file accepted, in MB (1 MB = 1,000,000 bytes) |
| `IMPORT_MAX_MB` | `500` | Largest workspace export (zip) accepted by Workspace settings, Import, and the import API ([export-import.md](export-import.md)) |
| `TRANSCRIBE_IDLE_UNLOAD_MINUTES` | `5` | Free the model's memory after this long with no work (`0` keeps it loaded) |

## Email

Optional. With email set up, "Forgot your password?" sends a reset link, new accounts from open
sign-up confirm their address, and a hosted server emails workspace owners about trials and failed
payments. Without it, nothing is ever emailed. Any SMTP service works; see [email.md](email.md).

| Variable | Default | Meaning |
|---|---|---|
| `SMTP_HOST` | none | The mail service's SMTP server, such as `smtp.resend.com`. Email stays off until this and `BASE_URL` are set: links in emails always use `BASE_URL` |
| `SMTP_PORT` | `587` | `587` for STARTTLS, `465` for SSL |
| `SMTP_SECURITY` | `starttls` | `starttls`, `ssl`, or `none` (only for a relay on the same machine) |
| `SMTP_USERNAME` | none | The SMTP user name the service gives you |
| `SMTP_PASSWORD` | none | The SMTP password or API key the service gives you |
| `MAIL_FROM` | app name and `SMTP_USERNAME` | Sender, such as `Vaundro <no-reply@research.example.com>`. The service must allow this address (its domain set up there) |
| `MAIL_REPLY_TO` | none | Where replies go, such as your support address |
| `MAIL_BACKEND` | `smtp` | `resend` sends through Resend's HTTPS API instead of SMTP, for hosts that block SMTP (Railway's Trial and Hobby plans); needs `MAIL_FROM`. `memory` keeps messages in the process instead of sending them (tests) |
| `RESEND_API_KEY` | `SMTP_PASSWORD` | Resend API key for `MAIL_BACKEND=resend`. Unset = the key already in `SMTP_PASSWORD` |
| `RESEND_WEBHOOK_SECRET` | none | Signing secret of a Resend webhook pointed at `/hooks/resend`, so bounces and spam reports are counted ([alerts.md](alerts.md#email-bounces)) |
| `EMAIL_CHECK_SIGNUPS` | on when email is set up | `false` lets new accounts (open sign-up and invite links) in without confirming their address. Accounts made at `/setup` are never asked |
| `MAIL_ONLY_TO` | none | Only these recipients get email: addresses and whole domains, comma-separated (`me@example.com, @example.com`). Messages to anyone else are logged as held and not sent. For a staging copy; with `STAGING=true`, unset means nobody gets email |

## Terms at sign-up

Optional, for a hosted service. With both `TERMS_URL` and `TERMS_VERSION` set, sign-up has a box
the person ticks to agree to the terms, and their account keeps the version they agreed to and
when (also in the audit log). Never on in demo mode.

| Variable | Default | Meaning |
|---|---|---|
| `TERMS_URL` | none | Where your terms are published, such as `https://example.com/terms` |
| `TERMS_VERSION` | none | A label for the current terms, such as `2027-02-15`. Change it when the terms change: everyone is asked to agree again the next time they open a page. The API and MCP keep working in between |
| `PRIVACY_URL` | none | Your privacy policy, linked under the box |

## MCP server

| Variable | Default | Meaning |
|---|---|---|
| `VAUNDRO_TOKEN` | none | For the MCP server on stdio: the API token of the account it acts as. See [mcp.md](mcp.md) |
| `MCP_HTTP` | `false` | Serve the MCP server inside the web app at `BASE_URL/mcp`, for clients that connect over HTTP with an API token. Not in the demo. See [mcp.md](mcp.md) |

## Railway audit log copy

Only for servers hosted on Railway. See [backups.md](backups.md#railway) and the security
page's activity log section.

| Variable | Default | Meaning |
|---|---|---|
| `RAILWAY_AUDIT_TOKEN` | none | A Railway workspace (or account) token. Turns the copy on |
| `RAILWAY_AUDIT_INTERVAL_MINUTES` | `360` | How often to copy (`0` = only with `vaundro railway-audit copy`) |
| `RAILWAY_AUDIT_WORKSPACE_ID` | looked up | Railway workspace to read |
| `RAILWAY_AUDIT_PROJECT_ID` | `RAILWAY_PROJECT_ID` | Project to keep entries for; `all` keeps every project in the workspace |
| `RAILWAY_PROJECT_ID` | set by Railway | Railway sets it; don't set it yourself |
| `RAILWAY_API_URL` | `https://backboard.railway.com/graphql/v2` | Railway's API address |

## Nightly off-site copy

An encrypted copy of the whole database, made every night and uploaded to S3-compatible storage
such as Cloudflare R2. Off until the first five are set. Setup and restore steps:
[backups.md](backups.md#nightly-encrypted-copy-to-r2-or-s3).

| Setting | Default | What it does |
|---|---|---|
| `BACKUP_S3_ENDPOINT` | none | The storage's address, e.g. `https://<account id>.r2.cloudflarestorage.com` |
| `BACKUP_S3_BUCKET` | none | Bucket to put copies in |
| `BACKUP_S3_ACCESS_KEY_ID` | none | Access key with write access to that bucket only |
| `BACKUP_S3_SECRET_ACCESS_KEY` | none | Its secret |
| `BACKUP_AGE_RECIPIENT` | none | `age1...` public key the copy is encrypted to. Keep the private key off the server |
| `BACKUP_S3_REGION` | `auto` | `auto` for R2; the bucket's region on other services |
| `BACKUP_PREFIX` | empty | Put before each copy's name, e.g. `prod/` |
| `BACKUP_HOUR_UTC` | `18` | Hour of the nightly copy in UTC (18 = 03:00 in Seoul) |
| `BACKUP_KEEP_DAYS` | `30` | How many days the bucket's lifecycle rule keeps each copy. Vaundro doesn't delete copies; this only tells people, next to the delete buttons, when deleted data is gone from backups too. Set it to match the rule |

## Alerts

Email to the operator when the site is down, server errors pile up, a backup or audit copy
stops, or recordings wait with no worker. Off until `ALERT_EMAIL` is set and email is set up.
See [alerts.md](alerts.md).

| Setting | Default | What it does |
|---|---|---|
| `ALERT_EMAIL` | none | Where alerts go |
| `ALERT_WATCH_URL` | none | Address to check every time, e.g. the web app's `/healthz` from the worker service |
| `ALERT_CHECK_MINUTES` | `5` | How often to check |
| `ALERT_REPEAT_HOURS` | `12` | Repeat an alert this often while the problem lasts |
| `ALERT_ERROR_THRESHOLD` | `5` | Server errors in one check before an alert |
| `ALERT_EMAIL_FAILURES` | `3` | Emails that couldn't be sent in about an hour before an alert |
| `ALERT_SPIKE_FACTOR` | `3` | A day with this many times the usual daily transcription or email counts as a spike |
| `ALERT_SPIKE_MIN_HOURS` | `3` | ...and only with at least this many hours transcribed that day |
| `ALERT_SPIKE_MIN_EMAILS` | `60` | ...or at least this many emails sent that day |
| `ALERT_SUPPORT_HOURS` | `4` | Email the operators this long before a support reply is due (0 = off) |

## Error reports

Send each error from the app and the transcription worker to [Sentry](https://sentry.io), with
personal details and interview text removed first. Off until `SENTRY_DSN` is set: a server
without it sends nothing. See [error-reports.md](error-reports.md).

| Setting | Default | What it does |
|---|---|---|
| `SENTRY_DSN` | none | The project's address from Sentry (Settings, Client Keys). Set it on each service that should report: the web app and the transcription worker |
| `SENTRY_ENVIRONMENT` | `production` (`demo` in the demo, `staging` with `STAGING=true`) | Name shown on each report |
| `SENTRY_RELEASE` | `vaundro@` version, plus the commit on Railway | Version shown on each report |

## Public demo

Only for a separate demo server with its own empty database. See the README's "Running a
public demo".

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_MODE` | `false` | Turns the server into a public demo |
| `DEMO_TTL_HOURS` | `24` | How long a visitor's copy lasts |
| `DEMO_STARTS_PER_HOUR` | `5` | New demos per IP address per hour (per /64 for IPv6). Needs the visitor's real address (`CLIENT_IP_HEADER`) |
| `DEMO_STARTS_PER_MINUTE` | `30` | New demos per minute from everyone together, so nobody can fill `DEMO_MAX_ACTIVE` in one burst |
| `DEMO_MAX_ACTIVE` | `500` | Refuse new demos above this many live copies |
| `USAGE_COUNTS` | `false` | Demo only: count a few actions as daily totals ([analytics.md](analytics.md)) |
| `USAGE_VIEW_PASSWORD` | empty | Demo only: password for the `/usage` page; empty means no page |
| `USAGE_KEEP_DAYS` | `400` | Demo only: days of counts to keep |
| `OPERATOR_EMAILS` | empty | Accounts (comma-separated email addresses) that may open the operator dashboard at `/ops`; they also need two-factor sign-in. Empty means no dashboard ([admin-dashboard.md](admin-dashboard.md)) |
| `COST_RAILWAY_USD`, `COST_R2_USD`, `COST_RESEND_USD`, `COST_SENTRY_USD`, `COST_OTHER_USD` | `0` | Monthly bills in US dollars, for the estimated costs and margin per plan on `/ops` ([admin-dashboard.md](admin-dashboard.md)) |
| `COST_TRANSCRIPTION_PER_HOUR_USD` | `0.04` | What an hour of audio costs to transcribe, for the same estimate (measured on 18 Dec 2026) |
| `SUPPORT_REPLY_HOURS` | `24` | Hours the operator has to answer a support request ([support.md](support.md)) |
| `SUPPORT_PRIORITY_REPLY_HOURS` | `8` | The same for workspaces on the Business plan |

## Hosted service

Only for the paid hosted service. Self-hosted servers leave all of these unset. See
[hosted.md](hosted.md).

| Variable | Default | Meaning |
|---|---|---|
| `HOSTED` | `false` | Turns on plans, limits and billing |
| `HOSTED_TRIAL_DAYS` | `14` | Days a person's first workspace can be used, free and with no card, before it needs a plan (later ones start without a trial) |
| `POLAR_SERVER` | `sandbox` | `sandbox` or `production` |
| `POLAR_ACCESS_TOKEN` | none | Polar organization token |
| `POLAR_WEBHOOK_SECRET` | none | The webhook endpoint's secret |
| `POLAR_PRODUCT_STARTER` | none | Polar product id of the Starter plan |
| `POLAR_PRODUCT_TEAM` | none | Polar product id of the Team plan |
| `POLAR_PRODUCT_BUSINESS` | none | Polar product id of the Business plan |
| `POLAR_PRODUCT_STARTER_YEARLY` | none | Polar product id of the yearly Starter plan |
| `POLAR_PRODUCT_TEAM_YEARLY` | none | Polar product id of the yearly Team plan |
| `POLAR_PRODUCT_BUSINESS_YEARLY` | none | Polar product id of the yearly Business plan |
| `POLAR_LAUNCH_DISCOUNT_STARTER` | none | Polar discount id of Starter's launch offer |
| `POLAR_LAUNCH_DISCOUNT_TEAM` | none | Polar discount id of Team's launch offer |
| `POLAR_LAUNCH_DISCOUNT_BUSINESS` | none | Polar discount id of Business's launch offer |
| `POLAR_LAUNCH_DISCOUNT_STARTER_YEARLY` | none | Polar discount id of Starter's yearly launch offer (first year) |
| `POLAR_LAUNCH_DISCOUNT_TEAM_YEARLY` | none | Polar discount id of Team's yearly launch offer (first year) |
| `POLAR_LAUNCH_DISCOUNT_BUSINESS_YEARLY` | none | Polar discount id of Business's yearly launch offer (first year) |
| `LAUNCH_OFFER_LIMIT` | none | How many founding customers get the launch offer, monthly and yearly together (none = only Polar's own limit) |
| `CONTACT_PLANS` | `business` | Plans sold by talking to you instead of at checkout (comma-separated plan keys). Billing shows a Contact us link for them, checkout refuses them and Change plan doesn't offer them; subscriptions already on them keep working. Empty = every plan at checkout. Empty it together with `business_checkout = true` in `release.toml` (step 81) |
| `SALES_EMAIL` | `hello@vaundro.com` | Where the Contact us link for those plans writes to |
| `STAGING` | `false` | A private staging copy for checks before a release ([releases.md](releases.md#staging)): a banner on every page, never indexed, email only to `MAIL_ONLY_TO`, and the server refuses to start with `POLAR_SERVER=production` |

## Build options (Docker image)

| Build argument | Default | Meaning |
|---|---|---|
| `EXTRAS` | empty | `transcribe` adds the speech libraries (about 150 MB) |
| `PRELOAD_MODEL` | empty | A model name, such as `whisper-turbo`, to download into the image at build time |

## For developers

| Variable | Meaning |
|---|---|
| `TEST_DATABASE_URL` | Postgres database for the tests. The suite wipes it |
| `VAUNDRO_REQUIRE_QC` | `1` makes the transcription quality check fail instead of skip when its models are missing (CI sets it) |

## Staging browser tests

Only the test runner uses `VAUNDRO_E2E_BASE_URL` (the staging origin), `VAUNDRO_E2E_EMAIL` and
`VAUNDRO_E2E_PASSWORD` (a dedicated account). Leave them unset for the in-process tests.
See [Browser checks](releases.md#browser-checks).

from functools import lru_cache

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Vaundro"
    database_url: str = "postgresql+psycopg://app:app@localhost:5432/app"

    # Encrypts API keys that workspaces save in the database. Without it,
    # workspaces cannot save keys (AI_API_KEY still works).
    secret_key: SecretStr | None = None

    # AI on your own key. A workspace's saved key wins over these.
    ai_provider: str = "anthropic"          # anthropic | openai | azure | fake (fake: offline, for tests and demos)
    # Falls back to ANTHROPIC_API_KEY (anthropic) or OPENAI_API_KEY (openai). Local servers such
    # as Ollama need no key.
    ai_api_key: SecretStr | None = None
    ai_model: str | None = None             # default per provider (anthropic: claude-opus-5-5; openai: none, required)
    # openai provider: any OpenAI-compatible chat completions API, e.g. http://localhost:11434/v1
    # for Ollama. Unset = https://api.openai.com/v1.
    ai_base_url: str | None = None
    # azure provider: AI_BASE_URL is the resource endpoint (https://NAME.openai.azure.com), AI_MODEL
    # the deployment name. Unset AI_API_VERSION uses Azure's v1 API; set it (e.g. 2024-10-21) for
    # the older /openai/deployments/... URLs.
    ai_api_version: str | None = None
    # How long to wait for one answer. Local models on a CPU can be slow.
    ai_timeout_seconds: float = 600
    # May a workspace point AI at a private or local address (Ollama on this machine, a server on
    # the office network)? Unset = yes when self-hosted, no when HOSTED=true. See app/ai/endpoints.py.
    ai_allow_private_urls: bool | None = None
    # Webhooks (app/webhooks.py): may an owner send them to a private or local address, or over plain http?
    # Off by default everywhere; a self-hosted server can turn it on for tools on its own network.
    webhook_allow_private_urls: bool = False
    # Send webhook messages from a background thread in the app. Tests turn it off and send by hand.
    webhooks_background: bool = True
    # Run queued AI tag suggestions for new interviews (app/ai/tag_suggest.py) from a background thread in the app.
    # Tests turn it off and run them by hand.
    tag_suggestions_background: bool = True
    # Run AI work queued by automations (summary on upload, app/automations.py) from a background thread in the app.
    automations_background: bool = True
    # Search by meaning (app/meaning.py, docs/search-by-meaning.md). MEANING_SEARCH=off turns it off for the whole
    # server. The built-in model (bge-small-en-v1.5) needs the `meaning` extra and pgvector in Postgres; it is
    # loaded into the app's memory (about 300 MB) the first time something is searched or indexed.
    meaning_search: bool = True
    meaning_model_dir: str = "/models/meaning"   # where the built-in model's files are kept (fetched once)
    meaning_threads: int = 2                     # CPU threads the built-in model uses
    # Turn new and changed interviews into vectors from a background thread in the app. Tests run it by hand.
    meaning_background: bool = True
    ai_effort: str = "medium"               # low | medium | high | xhigh | max
    # Upper limit on interview text sent in one AI request. Bigger projects get a
    # clear error (themes, summaries) or a narrowed, disclosed search (Q&A),
    # never silent truncation.
    ai_max_input_chars: int = 400_000

    # Accounts. The first person to open a fresh instance creates the first
    # account at /setup. After that, new accounts come from invite links, unless
    # ALLOW_SIGNUP=true (for a hosted instance with open sign-up).
    allow_signup: bool = False
    # If set, /setup asks for this value too, so nobody else can claim a fresh
    # instance that is already on the internet.
    setup_token: SecretStr | None = None
    # A login lasts at most SESSION_DAYS from sign-in, and ends sooner after
    # SESSION_IDLE_MINUTES without any request (0 turns the idle sign-out off).
    session_days: int = 30
    session_idle_minutes: int = 120
    # Deleted projects, interviews, highlights, tags, reports and decision notes stay in the workspace's
    # recycle bin this many days before they are deleted for good (app/recycle_bin.py). 0 = no bin: deleting
    # is final straight away.
    bin_days: int = 30
    # Session cookie "Secure" flag. Unset = on when the request came over https.
    cookie_secure: bool | None = None
    # Header holding the visitor's address, set by a proxy that overwrites it on every
    # request. "auto" = X-Real-IP on Railway (its edge replaces any copy a visitor sends),
    # else the connection's address after FORWARDED_ALLOW_IPS; "none" = always the
    # connection's address. Never name a header visitors can write themselves.
    client_ip_header: str = "auto"
    # Public URL, e.g. https://research.example.com. Used for invite links and
    # to check the Origin of form posts. Unset = taken from the request.
    base_url: str | None = None
    # Google Drive import (app/integrations/drive.py): an OAuth client from Google Cloud with the Drive read-only
    # scope. Off unless both are set. Its redirect URI must be <BASE_URL>/integrations/google/callback.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Sign-in with Google, Apple and GitHub (app/social_login.py, docs/configuration.md#sign-in-with-google-apple-and-github).
    # Each button shows only when its provider's values are all set (and SECRET_KEY). Callback URLs:
    # <BASE_URL>/auth/google/callback, /auth/apple/callback, /auth/github/callback.
    google_signin_client_id: str | None = None
    google_signin_client_secret: SecretStr | None = None
    apple_signin_client_id: str | None = None   # the Services ID, e.g. com.example.signin
    apple_signin_team_id: str | None = None
    apple_signin_key_id: str | None = None
    apple_signin_private_key: SecretStr | None = None  # the .p8 file's text (PEM); \n may stand for line breaks
    github_signin_client_id: str | None = None
    github_signin_client_secret: SecretStr | None = None

    # Copy the hosting platform's audit log (who opened the server or database) into
    # this database, kept at least a year. Only for instances hosted on Railway, whose
    # own retention is 48 hours (Trial/Hobby) or 30 days (Pro). Off unless the token is
    # set: a Railway workspace token (or account token) from Railway's account settings.
    railway_audit_token: SecretStr | None = None
    # Railway workspace to read. Unset = looked up from RAILWAY_PROJECT_ID, which Railway sets.
    railway_audit_workspace_id: str | None = None
    # Keep entries for this project plus workspace-level ones (members, tokens).
    # Unset = RAILWAY_PROJECT_ID; "all" = every project in the workspace.
    railway_audit_project_id: str | None = None
    railway_project_id: str | None = None   # set by Railway itself
    railway_audit_interval_minutes: int = 360  # 0 = no background copying (use `vaundro railway-audit copy`)
    railway_api_url: str = "https://backboard.railway.com/graphql/v2"

    # Nightly encrypted copy of the database to S3-compatible storage such as Cloudflare R2
    # (docs/backups.md). Off unless the endpoint, bucket, both keys and the age recipient are set.
    # The copy is encrypted to BACKUP_AGE_RECIPIENT, a public key: keep its private key off the server.
    backup_s3_endpoint: str | None = None           # e.g. https://<account id>.r2.cloudflarestorage.com
    backup_s3_bucket: str | None = None
    backup_s3_access_key_id: str | None = None
    backup_s3_secret_access_key: SecretStr | None = None
    backup_s3_region: str = "auto"                  # "auto" for R2; the bucket's region elsewhere
    backup_age_recipient: str | None = None         # age1..., from `age-keygen`
    backup_prefix: str = ""                         # e.g. "prod/" to keep several servers apart
    backup_hour_utc: int = 18                       # 18:00 UTC = 03:00 in Seoul
    # How long the bucket keeps each copy (its own lifecycle rule deletes them; Vaundro never does). Only said next
    # to the delete buttons, so people know when deleted data is gone from backups too. Match it to the rule.
    backup_keep_days: int = 30

    # Alerts by email (docs/alerts.md): the site down, server errors, a stopped backup or audit
    # copy, recordings waiting with no worker. Off until ALERT_EMAIL is set (and email, SMTP_HOST).
    alert_email: str | None = None
    alert_watch_url: str | None = None       # e.g. https://app.example.com/healthz, from another service
    alert_check_minutes: int = 5
    alert_repeat_hours: int = 12             # repeat while a problem lasts
    alert_error_threshold: int = 5           # server errors in one check before an alert
    # Automatic ops responses (master plan step 31, docs/alerts.md): failed recordings, email that can't be sent
    # or bounces, and days that cost far more than usual.
    alert_email_failures: int = 3            # emails that couldn't be sent in an hour before an alert
    alert_spike_factor: float = 3.0          # a day this many times the 7-day daily average is a spike
    alert_spike_min_hours: float = 3.0       # ...and at least this many hours transcribed in the day
    alert_spike_min_emails: int = 60         # ...or this many emails sent in the day
    alert_support_hours: float = 4.0         # email the operators this long before a support reply is due
    resend_webhook_secret: SecretStr | None = None  # Resend's webhook signing secret (whsec_...): bounce counts

    # Error reports to Sentry (docs/error-reports.md): each unhandled error with its stack trace, never
    # interview text, request bodies, query strings, cookies, headers, IP addresses or who was signed in.
    # Off unless SENTRY_DSN is set (the project's DSN from Sentry); then nothing else is needed.
    sentry_dsn: SecretStr | None = None
    sentry_environment: str | None = None   # unset = demo, staging or production, from DEMO_MODE and STAGING
    sentry_release: str | None = None       # unset = vaundro@<version>+<commit> (commit from Railway)

    # Email (docs/email.md): password resets by email, an address check for open sign-up, and
    # billing notices on a hosted server. Off until SMTP_HOST is set; then "Forgot your password?"
    # sends a link instead of pointing at `vaundro reset-password`. Any SMTP service works.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_security: str = "starttls"       # starttls | ssl | none (none only for a relay on the same machine)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    mail_from: str | None = None          # e.g. "Vaundro <no-reply@example.com>"; must be allowed by the service
    mail_reply_to: str | None = None      # where replies go, e.g. a support address
    mail_backend: str = "smtp"            # smtp | resend (HTTPS API, for hosts that block SMTP) | memory (tests)
    resend_api_key: SecretStr | None = None  # for MAIL_BACKEND=resend; unset = SMTP_PASSWORD
    # New accounts from open sign-up (ALLOW_SIGNUP) confirm their address before they can use the app.
    # Unset = on whenever email is set up. Accounts from invites and /setup are not asked.
    email_check_signups: bool | None = None
    # Only these recipients get email: a comma-separated list of addresses ("me@example.com") and
    # whole domains ("@example.com"). Everyone else's message is logged as held and not sent. Unset = no
    # limit, except on a staging copy (STAGING=true), where unset means nobody gets email.
    mail_only_to: str = ""

    # A private staging copy (docs/releases.md#staging): a banner on every page, never indexed, email only to
    # MAIL_ONLY_TO, and it refuses to start with POLAR_SERVER=production so it can never take real money.
    staging: bool = False

    # Terms at sign-up (docs/hosted.md): when TERMS_URL and TERMS_VERSION are set, sign-up has a
    # box the person ticks to agree to the terms, and the version they agreed to is recorded.
    # Change TERMS_VERSION (e.g. "2027-02-15") when the terms change: everyone agrees again
    # the next time they open a page. Off when unset, and always off in demo mode.
    terms_url: str | None = None
    terms_version: str | None = None
    privacy_url: str | None = None       # linked under the box, e.g. https://vaundro.com/privacy

    # Public demo (see app/demo_mode.py). Only on a separate instance with its own, empty
    # database: each visitor gets a throwaway copy of the sample workspace, AI answers come
    # from prepared results, and uploads, invites, tokens and passwords are off.
    demo_mode: bool = False
    demo_ttl_hours: int = 24          # each visitor's copy is deleted this long after it was made
    demo_starts_per_hour: int = 5     # new demos per IP address per hour
    demo_starts_per_minute: int = 30  # new demos per minute from everyone together
    demo_max_active: int = 500        # refuse new demos above this many live copies
    # Launch counts (app/usage.py): daily totals of a fixed list of 12 events, nothing else.
    # Works only together with DEMO_MODE=true, so a self-hosted install never counts anything.
    usage_counts: bool = False
    usage_view_password: str = ""     # unset = no /usage page
    usage_keep_days: int = 400        # daily totals older than this are deleted

    # The operator's admin dashboard at /ops (app/ops.py, docs/admin-dashboard.md): revenue, customers, usage and
    # server health, from account details only. Off unless set: a comma-separated list of account email addresses
    # that may open it. Those accounts also need two-factor sign-in turned on. Everyone else gets "not found".
    operator_emails: str = ""
    # Monthly running costs in US dollars, for the estimated margin per plan on /ops. All optional (0 = not set).
    cost_railway_usd: float = 0
    cost_r2_usd: float = 0
    cost_resend_usd: float = 0
    cost_sentry_usd: float = 0
    cost_other_usd: float = 0
    # What an hour of audio costs to transcribe (server time), measured on 18 Dec 2026.
    cost_transcription_per_hour_usd: float = 0.04

    # Plans sold by talking to us instead of at checkout (comma-separated plan keys). Business stays "Contact us"
    # until its launch package is ready. Billing shows a Contact us link to SALES_EMAIL for these plans, checkout
    # refuses them and Change plan doesn't offer them; subscriptions already on them keep working as before.
    contact_plans: str = "business"
    sales_email: str = "hello@vaundro.com"

    # Support requests (app/support.py, docs/support.md): how many hours we give ourselves to answer a request,
    # and a shorter time for workspaces on a plan with priority support (Business). The reply reminder (step 31)
    # reads each request's deadline; these only set it.
    support_reply_hours: int = 24
    support_priority_reply_hours: int = 8

    # Serve the read-only MCP server inside the web app at BASE_URL/mcp, for MCP clients that connect over
    # HTTP with an API token (docs/mcp.md). Off by default; `python -m app.mcp_server --http` still works.
    mcp_http: bool = False

    # Hosted plans (app.vaundro.com). Off by default: self-hosted installs have no plans,
    # limits or billing pages, and none of the settings below are read. See docs/hosted.md.
    hosted: bool = False
    # Days a new workspace can be used, free and with no card, before it needs a plan
    # (0 = it needs a plan straight away). Hosted plans come with a 14-day trial.
    hosted_trial_days: int = 14
    # Polar (merchant of record). "sandbox" talks to sandbox-api.polar.sh, "production" to api.polar.sh.
    polar_server: str = "sandbox"
    polar_access_token: SecretStr | None = None     # organization access token, scopes checkouts:write, customer_sessions:write
    polar_webhook_secret: SecretStr | None = None   # the endpoint's whsec_... secret
    polar_product_starter: str | None = None        # Polar product ids of the three monthly plans
    polar_product_team: str | None = None
    polar_product_business: str | None = None
    polar_product_starter_yearly: str | None = None  # Polar product ids of the three yearly plans (all three, or none)
    polar_product_team_yearly: str | None = None
    polar_product_business_yearly: str | None = None
    # Launch offer: one Polar discount per monthly plan (fixed amount off for 12 months, limited to
    # that plan's monthly product), and one per yearly plan (fixed amount off once, limited to that
    # plan's yearly product). Unset = no launch offer there. docs/hosted.md has the amounts.
    polar_launch_discount_starter: str | None = None
    polar_launch_discount_team: str | None = None
    polar_launch_discount_business: str | None = None
    polar_launch_discount_starter_yearly: str | None = None
    polar_launch_discount_team_yearly: str | None = None
    polar_launch_discount_business_yearly: str | None = None
    # How many founding customers get the launch offer. Unset = no limit in Vaundro (Polar's own
    # "maximum redemptions" on the discounts still applies). Set it on the server, not in the repo.
    launch_offer_limit: int | None = None

    # Transcribing uploaded recordings on this server (docs/transcription.md). Needs the
    # "transcribe" extra (pip install "vaundro[transcribe]", or the Docker image built with
    # EXTRAS=transcribe). The recording never leaves the server and is deleted once its
    # transcript is made.
    #   off    - recordings can't be uploaded (the default)
    #   worker - uploads wait in the database for `vaundro transcribe worker`, run as its own
    #            container or process (recommended: transcription is heavy on the CPU)
    #   app    - the web app transcribes in a background thread itself (one container, small teams)
    transcribe: str = "off"
    transcribe_model: str = "whisper-turbo"    # whisper-turbo | parakeet-v3 | whisper-small (app/transcription/models.py)
    transcribe_model_dir: str = "/models"      # model files are downloaded here once (about 1 GB for whisper-turbo)
    transcribe_threads: int = 2                # CPU threads for one transcription
    transcribe_speakers: bool = True           # tell speakers apart ("Speaker 1", "Speaker 2")
    transcribe_max_minutes: int = 120          # longest recording accepted (memory: about 4 MB per minute while it runs)
    # Largest file accepted, in MB (1 MB = 1,000,000 bytes). Unset: 100 on hosted servers, which sit behind
    # Cloudflare (it refuses any request over 100 MiB), and 500 everywhere else. Self-hosters can set more.
    transcribe_max_upload_mb: int | None = None
    transcribe_idle_unload_minutes: float = 5
    # Workspace re-import (app/workspace_import.py): largest export zip accepted through the web page or the API.
    import_max_mb: int = 500  # free the model's memory after this long with no work (0 = keep it loaded)

    @field_validator("database_url", mode="before")
    @classmethod
    def _psycopg_driver(cls, v):
        # Railway, Heroku-style hosts and most managed Postgres hand out
        # postgres:// or postgresql:// URLs. SQLAlchemy reads those as psycopg2,
        # which isn't installed, so point them at psycopg 3.
        if isinstance(v, str):
            for prefix in ("postgres://", "postgresql://"):
                if v.startswith(prefix):
                    return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("secret_key", "ai_api_key", "ai_model", "ai_base_url", "ai_api_version", "ai_allow_private_urls", "setup_token", "base_url", "cookie_secure",
                     "google_signin_client_id", "google_signin_client_secret", "apple_signin_client_id",
                     "apple_signin_team_id", "apple_signin_key_id", "apple_signin_private_key",
                     "github_signin_client_id", "github_signin_client_secret",
                     "railway_audit_token", "railway_audit_workspace_id", "railway_audit_project_id",
                     "railway_project_id", "backup_s3_endpoint", "backup_s3_bucket", "backup_s3_access_key_id",
                     "backup_s3_secret_access_key", "backup_age_recipient", "alert_email", "alert_watch_url", "sentry_dsn", "sentry_environment", "sentry_release", "resend_api_key", "resend_webhook_secret", "polar_access_token", "polar_webhook_secret", "polar_product_starter",
                     "polar_product_team", "polar_product_business", "polar_product_starter_yearly",
                     "polar_product_team_yearly", "polar_product_business_yearly", "polar_launch_discount_starter",
                     "polar_launch_discount_team", "polar_launch_discount_business", "polar_launch_discount_starter_yearly",
                     "polar_launch_discount_team_yearly", "polar_launch_discount_business_yearly", "launch_offer_limit", "transcribe_max_upload_mb", mode="before")
    @classmethod
    def _blank_is_unset(cls, v):
        # docker-compose passes unset variables as empty strings.
        return None if isinstance(v, str) and not v.strip() else v


    @model_validator(mode="after")
    def _staging_never_charges(self):
        if self.staging and self.polar_server == "production":
            raise ValueError("STAGING=true with POLAR_SERVER=production: a staging copy only talks to Polar's "
                             "sandbox. Set POLAR_SERVER=sandbox.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

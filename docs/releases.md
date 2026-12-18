# Releases: main, live and staging

How changes reach the hosted service. Self-hosted servers don't need any of this: they update
from tagged images ([updating.md](updating.md)).

## Where each branch goes

| Branch | Deploys to | Railway service |
|---|---|---|
| `main` | the private staging copy | `staging` (its own database) |
| `main` | the public demo, demo.vaundro.com | `demo` (its own database) |
| `main` | the website, vaundro.com | Cloudflare Pages, not Railway |
| `live` | the hosted app, app.vaundro.com | `vaundro` |
| `live` | the transcription worker | `transcribe` |

A merge to `main` changes the staging copy, the demo and the website. The hosted app changes only
when `live` moves. (The branch is `live`, not `release`: the old `release/v0.1.0` branches would clash
with that name.)

The transcription worker follows `live` because it shares the hosted app's database. The app
runs `alembic upgrade head` when it starts and the worker doesn't, so a worker on newer code than
the app could read columns that don't exist yet. The demo and staging have their own databases,
so they can run ahead on `main`.

The website follows `main`, so it can describe a feature before the hosted app has it. A site
change that announces a new feature merges once that feature is released.

## How a release happens

1. Merge to `main` once the tests pass. Railway deploys it to staging and the demo.
2. Check that staging has deployed the commit and `/healthz` answers `ok`. In GitHub Actions,
   select **staging-e2e → Run workflow**, choose `main` and wait for the [browser checks](#browser-checks)
   to pass before moving `live`. If billing
   changed, run the sandbox checks in [hosted.md](hosted.md#setting-it-up) step 5. If the release
   has a migration, the staging deploy log shows `alembic upgrade` reaching it.
3. Move `live` to that commit:

   ```sh
   python3 scripts/release_app.py --dry-run   # what would go out
   python3 scripts/release_app.py             # the newest commit on main
   python3 scripts/release_app.py 50e59c6     # or a given commit on main
   ```

   Run it in a clone of the repository. The script checks with the GitHub CLI (`gh api`), then
   moves `live` with a plain `git push`, never forced. It refuses unless the commit is on `main`, `live` can
   fast-forward to it, and the `tests` workflow passed on it. It lists what goes out and warns
   when there is a migration.
4. The push to `live` runs the `tests` workflow again on that commit. Railway's "Wait for CI"
   holds the app and the worker until it passes, then deploys both.
5. Check https://app.vaundro.com/healthz and `/healthz/backup`.

A release needs no separate sign-off: once a commit has passed the tests and the staging checks
in step 2, move `live` to it. "Wait for CI" is on for the `vaundro` and `transcribe` services, so
a commit whose tests fail on `live` never deploys.

Never commit straight to `live`, force-push it or delete it: the hosted app deploys from it.

### Hotfix

When `main` has work that shouldn't go live yet and the hosted app needs a fix now: branch from
`live`, open a pull request into `live` with the fix, and merge it once the tests pass.
Then merge `live` into `main` with a merge commit (not squash), so `live` is again part of
`main` and the next release can fast-forward.

### Going back

In Railway, the `vaundro` service, Deployments, an earlier deployment, Redeploy. Only when the
release you're undoing had no migration: older code can't start on a database that a newer
migration changed (`alembic upgrade head` can't find the newer revision). After a migration, fix
forward on `main` and release again, or use a hotfix.

## Staging

A private copy of the hosted app that runs `main`, for billing tests against Polar's sandbox and
for checks before each release. It is a separate Railway service with its own Postgres database:
nothing is shared with the hosted app, and no customer data is ever copied into it.

`STAGING=true` puts a banner on every page, asks search engines not to index it, sends email only
to the addresses in `MAIL_ONLY_TO` (nobody when unset), and makes the server refuse to start
with `POLAR_SERVER=production`, so it can't take real money.

It uses Railway's generated address (`something.up.railway.app`), not a vaundro.com name: it
isn't linked from anywhere, sign-up is closed, and Polar's sandbox webhook can reach it there.

### Browser checks

Once, create a confirmed staging account with password sign-in and a single writable workspace
with slug `staging-e2e` (name it **Staging E2E**). Keep it empty of other research, integrations
and automations. Add the HTTPS origin, email and password as GitHub Actions repository secrets
`STAGING_E2E_URL`, `STAGING_E2E_EMAIL` and `STAGING_E2E_PASSWORD`. The workflow runs by hand only.

Expect two passes (paste, highlight, tag and search, plus keyboard shortcuts) and four skips
(email verification and journeys needing another account). Polar checkout and server restore
stay separate from these browser checks. Each test deletes its own temporary project through
the API, even on failure. Normal recycle bin retention applies.

To run locally against staging, install the [browser dependencies](../CONTRIBUTING.md), set
`VAUNDRO_E2E_BASE_URL`, `VAUNDRO_E2E_EMAIL` and `VAUNDRO_E2E_PASSWORD` in the test process
and run `pytest tests/browser -q -rs`. No local database is needed.

### Variables

On the `staging` service only. Write them from scratch; never copy the hosted app's.

| Variable | Value |
|---|---|
| `DATABASE_URL` | `${{StagingPostgres.DATABASE_URL}}` |
| `STAGING` | `true` |
| `HOSTED` | `true` |
| `BASE_URL` | `https://${{RAILWAY_PUBLIC_DOMAIN}}` |
| `SECRET_KEY` | a new random value (`openssl rand -hex 32`) |
| `SETUP_TOKEN` | a new random value, asked once at `/setup` |
| `FORWARDED_ALLOW_IPS` | `*` |
| `MAIL_BACKEND`, `MAIL_FROM` and the Resend key | references to the `vaundro` service's, such as `${{vaundro.MAIL_FROM}}` |
| `MAIL_ONLY_TO` | the maintainer's own address (and any test addresses) |
| `POLAR_SERVER` | `sandbox` |
| `POLAR_ACCESS_TOKEN`, `POLAR_WEBHOOK_SECRET`, `POLAR_PRODUCT_*`, `POLAR_LAUNCH_DISCOUNT_*`, `LAUNCH_OFFER_LIMIT` | from the Polar sandbox, once it's set up ([hosted.md](hosted.md#setting-it-up)); webhook `https://STAGING ADDRESS/billing/polar/webhook` |

Leave out: `BACKUP_*` (staging data isn't worth keeping), `RAILWAY_AUDIT_TOKEN`, `ALERT_EMAIL`,
`OPERATOR_EMAILS` (add it only to try `/ops`), `DEMO_MODE`, `USAGE_*`, `ALLOW_SIGNUP` (create
accounts through `/setup` and invite links), and AI keys (workspaces bring their own).
`TRANSCRIBE` stays `off`; set it to `app` for a while to try a recording, then back.

### Cost

One small web service and one small Postgres on Railway, billed by use: roughly $3 to $5 a month
at Railway's prices in December 2026 (about $10 per GB of memory a month; the app idles around
200 to 300 MB, Postgres around 100 MB). Check the project's Usage page after a week.

## Setting up the branches on Railway

Done once, in this order, so the hosted app never points at a branch that doesn't exist:

1. Create `live` on GitHub from the newest `main` (Claude does it with `git push`).
2. Railway, `vaundro` service, Settings, Source: change the branch from `main` to `live`.
   "Wait for CI" stays on.
3. The same for the `transcribe` service.
4. Leave `demo` on `main`.
5. Add `StagingPostgres` and the `staging` service (from this repository, branch `main`, "Wait
   for CI" on), its variables above, and Settings, Networking, Generate Domain on port 8000.
6. Open `https://STAGING ADDRESS/setup` and create the first account with `SETUP_TOKEN`.

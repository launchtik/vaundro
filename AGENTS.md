# AGENTS.md

House rules for coding agents (Codex, Claude Code and others) working on Vaundro, an open-source,
self-hostable customer interview repository (a Dovetail alternative). FastAPI, SQLAlchemy 2.0, Alembic,
Postgres, server-rendered Jinja templates, no JavaScript build step.

**Read `CLAUDE.md` before you change code.** It holds the code layout, the data model and the access
rules every route must follow. This file holds the working rules. A task brief for each remaining
master-plan step is in `docs/agent-briefs/` (start with its README).

## Set up and run the tests

You need Python 3.12+ and Postgres 15+ (CI uses the `pgvector/pgvector:pg16` image). The suite wipes the
database it is given, so give it its own. `tests/test_meaning.py` needs the pgvector extension
(`postgresql-16-pgvector` from the PostgreSQL apt repository); where it can't be installed, run
`pytest --ignore=tests/test_meaning.py` and say so in the PR. CI runs it.

```sh
# Postgres (cloud containers usually have it installed)
sudo service postgresql start            # or: pg_ctlcluster 16 main start
sudo -u postgres psql -c "CREATE USER app WITH PASSWORD 'app' SUPERUSER;"
sudo -u postgres createdb -O app app_test

python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
export TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test
pytest -q -rs
```

- The whole suite must pass before you open a pull request. Skips are fine where the reason is a missing
  optional tool (speech models, Playwright, pgvector); say which skipped in the PR.
- Browser journeys: `pip install -e ".[dev,browser]" && playwright install chromium`, then
  `pytest tests/browser`. CI runs them on every pull request.
- The transcription quality gate (`tests/test_transcription_quality.py`) runs in CI with the speech models.
  Never loosen its limits to get green.
- Tests never call a real AI provider: use `FakeProvider` (see CLAUDE.md, "AI and MCP rules").

## Branches, pull requests and commits

- Work on a new branch from the latest `main`. One master-plan step (or one brief) per pull request.
- **Before opening the PR, rebase on the latest `main` and run the full suite again.** Other agents merge
  while you work.
- Commit author email: `351092765+launchtik@users.noreply.github.com` (name `launchtik`). Never use a
  personal Gmail or any other real address. Set it with
  `git config user.email 351092765+launchtik@users.noreply.github.com`.
- PR description: what changes for someone using Vaundro, in plain words, then how it was tested.
  Add a line to `CHANGELOG.md` under "Unreleased" when users see or do something new.
- **Never push to, commit to, force-push or delete the `live` branch.** `live` deploys app.vaundro.com.
  Releasing is a separate step (below) that happens only when the maintainer asks for it.
- Merging to `main` deploys the demo, the private staging copy and vaundro.com, so `main` must stay green.

## Database migrations

- Schema changes are new files in `migrations/versions/`, named `00NN_short_name.py`, with
  `revision = "00NN"` and `down_revision` = the newest existing number. Plain SQL via `op.execute`.
- Never edit a migration that is already on `main`.
- **Collisions:** two branches that both add `0050` make two Alembic heads and break start-up. Before
  opening the PR, after rebasing, check that your number is still the next free one
  (`ls migrations/versions | tail -3`). If someone merged one first, rename your file, its `revision`,
  its docstring and `down_revision`, then rerun the tests. `alembic heads` must show exactly one head.
- A new table or column that holds research must be added to the export and import
  (`app/export.py`, `app/workspace_import.py`, or `export.NOT_EXPORTED`); a test checks this.

## Rules for every change

- **English only.** No Korean (or other non-English) text in the app, site, docs or tests. The one
  exceptions are the Korean versions of the legal drafts in `docs/legal/` (the maintainer's decision, 18 Dec 2026)
  and the site's Korean text in `i18n/ko.json`, which the maintainer translates himself (23 Dec 2026): agents never
  write or edit Korean there, they only run `scripts/build_i18n.py import` on his files (see docs/website.md).
- **No secrets** in code, tests, docs, commits or chat. Config comes from environment variables; document
  each new one in `docs/configuration.md`. Never print or log an API key.
- Every new route checks the role (non-member gets 404, too-low role gets 403), as in CLAUDE.md "Access
  rules". Routes that return a transcript's full text call `access_log.record_view()`; owner and admin
  actions call `audit.record()`. Private projects must stay hidden everywhere (pages, API, MCP, export, AI).
- Plan-gated features go through `app/billing/__init__.py` (`FEATURES`, `require()`); set `built=True`
  once a feature is built.
- Deletes of research objects use `recycle_bin.put()`, not `db.delete()`.
- **Keep docs in step with features**: the matching file in `docs/`, `docs/feature-inventory.md`, and
  CLAUDE.md's layout section for a new module. The site (`site/`) and README list a feature as
  available only once it is built and tested.
- The public website redesign is a separate, later phase: don't restyle `site/` unless a brief says so.
- Stop and leave it for the maintainer (say so in the PR) when a step needs an account sign-up, money,
  a public post, legal wording, or a Railway / Polar / Cloudflare setting.

## Releasing (only when the maintainer asks)

Merging does not release the hosted app. When asked to release, follow `docs/releases.md`: check staging,
then run `python3 scripts/release_app.py --dry-run` and `python3 scripts/release_app.py` in a clone with
the GitHub CLI signed in. The script only fast-forwards `live` to a tested commit on `main`.

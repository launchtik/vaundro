# Contributing to Vaundro

Thanks for helping. Bug reports, importer fixes for real export files and
small, focused pull requests are the most useful things right now.

## Before you start

- **Bugs**: open an issue with the bug template. If it's a security problem,
  read [SECURITY.md](SECURITY.md) first and report it privately instead.
- **Features**: open an issue to talk about it before writing a large change,
  so your time isn't spent on something that doesn't fit.
- **An export file that doesn't import**: that's a great issue. Remove
  anything private from the file first (made-up names and text are fine), and
  say which tool and version it came from. The known formats are listed in
  [docs/recorder-formats.md](docs/recorder-formats.md).

## Running it locally

You need Python 3.12 or newer and Postgres 15 or newer.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # point DATABASE_URL at your local Postgres
alembic upgrade head
uvicorn app.main:app --reload
python -m app.demo              # optional: six sample interviews
```

The tests run against a real Postgres database, which they wipe each time, so
give them their own:

```sh
createdb app_test
TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test pytest
```

Every pull request needs the whole suite passing.

`tests/test_journeys.py` walks through the main things a person does (sign up,
highlight, search, invite, pay, export, restore and more) from start to end.
The same journeys clicked through in Chromium are in `tests/browser/`; they
skip unless Playwright is installed, and the `browser` workflow runs them on
every pull request:

```sh
pip install -e ".[dev,browser]" && playwright install chromium
TEST_DATABASE_URL=postgresql+psycopg://app:app@localhost:5432/app_test pytest tests/browser
```

For a manual run against staging, see [Browser checks](docs/releases.md#browser-checks).

## How the code is laid out

[CLAUDE.md](CLAUDE.md) describes the layout, the data model and the rules
every change follows. The short version:

- Every new route checks the person's role (see "Access rules" in CLAUDE.md).
  Someone who isn't a member gets a 404; a member with too low a role gets a 403.
- New routes that return a transcript's full text call `access_log.record_view()`.
  New owner or admin actions call `audit.record()`.
- Database changes are new numbered migrations in `migrations/versions/`;
  released migrations are never edited.
- Tests never call a real AI provider; use `FakeProvider`.
- No new JavaScript build step: the web UI is server-rendered templates.

## Pull requests

- One change per pull request, with a test for what it fixes or adds.
- Say what changes for someone using Vaundro, in a sentence or two.
- If it changes what users see or do, add a line to `CHANGELOG.md` under
  "Unreleased".

## Licence

Vaundro is licensed under AGPL-3.0-or-later. By sending a pull request you
agree that your contribution is licensed the same way.

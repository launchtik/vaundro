# Step 73: Organization usage dashboard and usage analytics

Master plan step 73. Plans: Business (Team for workspace analytics). Wave 3 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Business workspaces already share one transcription-hour pool (`app/billing/usage.py`). Show it: an
organization usage page, and usage analytics over time for Team owners.

## Done means

- Check and test that the pool really is shared across the covered workspaces (it should be already).
- `/org/usage`: hours used and left this month in total and per workspace, editors and viewers per
  workspace, API use, a 6-month history. Numbers only, never interview text.
- `/w/{slug}/usage` gains a 6-month history for Team and Business owners.
- Builds on step 72's `/org` and its access rules.

## Where to work

- `app/org_web.py`, `app/account_web.py` (`/w/{slug}/usage`), `app/billing/usage.py`, templates.

Migration: none expected. If one turns out to be needed, wait until step 71's PR has merged.

## Tests to add

- Totals match `transcription_usage`; a workspace outside the subscription isn't counted; access as in step 72.

## Docs to update

- `docs/organization.md`, `docs/hosted-guide.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

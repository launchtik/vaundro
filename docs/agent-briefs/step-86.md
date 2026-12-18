# Step 86: First add-ons: extra hours and extra Business workspaces

Master plan step 86. Plans: Hosted. Wave 12 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Sell extra transcription hours (packs of 10 / 50 / 100 a month) and extra Business workspaces once real
costs are known (step 85).

## Done means

- Add-ons are Polar products set in config (like the plan products); a workspace's hour limit and a
  Business subscription's workspace limit include active add-ons.
- At 100% of hours, the existing alert offers the add-on (step 13 notice already leaves room for it).
- Buying and cancelling go through Polar's checkout and webhooks; the step 12a rules hold when an add-on
  ends (nothing deleted; new transcription counts against the lower limit).

## Where to work

- `app/billing/__init__.py`, `app/billing/polar.py`, `app/billing/usage.py`, `app/billing/notices.py`, billing templates, `app/config.py`.

Migration: maybe one.

## Tests to add

- Webhook tests with fake Polar events for buy, renew, cancel; limits add up; downgrade rules.

## Docs to update

- `docs/hosted.md`, `docs/configuration.md`, site pricing only behind a `release.toml` switch. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- The prices (after step 85), the Polar sandbox products, and later the production products. Don't start before he gives prices.

# Step 51: Website update for paid plans (behind a switch)

Master plan step 51. Plans: Site. Wave 1 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Before paid plans open, the pricing section on vaundro.com should show the real limits and a way to start.
This is a content update, not the redesign (step 88 does that later).

## Done means

- Pricing table: "Recording transcription" shows 10 / 40 / 150 hours a month for Starter / Team / Business
  (from `app/billing/__init__.py`), not "set before launch".
- Starter and Team buttons say "Start free trial" and link to the hosted app's sign-up; Team stays marked
  as recommended; Business says "Contact us" (`mailto:hello@vaundro.com`).
- Only built features are listed as included; anything not built is marked as coming or removed.
- All of this sits behind a new `paid_plans = false` switch in `release.toml`, using the marked-block
  mechanism `scripts/release.py` already uses, so merging changes nothing on the live site until the
  switch is flipped. `python scripts/release.py check` passes with the switch off and on.
- English only. Same look as the current site.

## Where to work

- `site/index.html` (pricing table and FAQ), `release.toml`, `scripts/release.py` if it needs the new key, comparison pages only if they quote prices or limits.

Migration: none.

## Tests to add

- The existing release-switch tests (`tests/` for `scripts/release.py`) cover both states of `paid_plans`.

## Docs to update

- `docs/website.md`, `docs/release-checklist.md` (the switch).

## Needs Donghwa

- Flipping `paid_plans = true` is Donghwa's call: the site goes live from `main`. It belongs with step 52
  (paid plans switched on).

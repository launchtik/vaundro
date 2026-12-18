# Step 34: Costs and margin per plan on /ops

Master plan step 34. Plans: Internal (operator dashboard). Wave 2 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

The Infrastructure section of `/ops` shows server health, the queue and backups but not money. Add monthly
costs and an estimated margin per plan, so the operator sees whether each plan pays for itself.

## Done means

- Fixed monthly costs come from settings (for example `COST_RAILWAY_USD`, `COST_R2_USD`,
  `COST_RESEND_USD`, `COST_SENTRY_USD`, `COST_OTHER_USD`), all optional, default 0.
- Transcription cost per audio hour from a setting (`COST_TRANSCRIPTION_PER_HOUR_USD`, default 0.04,
  measured on 18 Dec 2026) times the hours used this month (already counted in `transcription_usage`).
- `/ops` shows: total monthly cost, revenue from the existing revenue view, and per plan: customers,
  revenue, transcription cost, a share of fixed cost (split by workspace count), margin. Labelled as an
  estimate.
- Account details and counts only, never interview text (same rule as the rest of `/ops`).

## Where to work

- `app/ops.py`, `app/templates/ops.html`, `app/config.py`, `docs/admin-dashboard.md`, `docs/configuration.md`

Migration: none expected.

## Tests to add

- Tests in the existing ops test file for the numbers with made-up costs and subscriptions, and that the section shows 0s cleanly when no cost is set.

## Docs to update

- `docs/admin-dashboard.md`, `docs/configuration.md`.

## Needs Donghwa

- The real monthly bills, typed into the Railway variables (step 85 refines this with real use).

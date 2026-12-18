# Step 75: Retention rules

Master plan step 75. Plans: Business. Wave 5 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Business owners set how long research is kept per workspace: interviews (and their highlights) older than
a set time are archived or deleted.

## Done means

- Per workspace: a period (months) and an action, archive (read-only, hidden from default views) or delete
  (through `recycle_bin.put()`, then permanent after the bin period).
- A preview shows what the next run would touch; owners get an email a week before deletions.
- A daily background job runs it, with an advisory lock; each run and each removal is audited.
- Step 12a rule: when the plan stops including retention, the schedule stops; nothing is deleted.
- Plan feature `retention` becomes `built=True`.

## Where to work

- New `app/retention.py`, `app/retention_web.py`, template, `app/main.py` lifespan thread, `app/billing/__init__.py`, export/import.

Migration: yes, one.

## Tests to add

- Preview equals what runs; archive vs delete; nothing runs after downgrade; private projects; the job is safe to run twice.

## Docs to update

- New `docs/retention.md`; the security page text only if it mentions retention. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Whether the hosted privacy policy should mention customer-set retention (legal wording is his).

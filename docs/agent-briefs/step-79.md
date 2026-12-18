# Step 79: Security alerts and AI governance

Master plan step 79. Plans: Business. Wave 9 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Business owners want to hear about unusual access and control how AI is used across their workspaces.

## Done means

- Security alerts to owners (inbox and email): many transcript views or exports by one person in a short
  time, a new API token, sign-in from a new device, 2FA turned off, a member added from outside the
  allowed domains. Thresholds have sensible defaults and are adjustable. Built from `audit_events` and
  `transcript_views`; no new tracking of people beyond what's already logged.
- AI governance at organization level (step 72): approved providers (anthropic, openai, azure) and
  servers; a workspace can't save AI settings outside them. Organization AI instructions added to
  `team.system_for`.
- AI usage per workspace: number of AI calls by kind per month (count in the existing results tables),
  shown on `/org/usage`.
- Plan features `security_alerts` and `ai_governance` (Business).

## Where to work

- New `app/security_alerts.py`; `app/ai/settings.py`, `app/ai/team.py`; `/org` pages; `app/billing/__init__.py`.

Migration: yes, one.

## Tests to add

- Each alert fires once at its threshold and not below; blocked providers are refused at save; counts match.

## Docs to update

- `docs/organization.md`, `docs/team-ai.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

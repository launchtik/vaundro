# Step 80: Service accounts, organization API management, audit log streaming

Master plan step 80. Plans: Business. Wave 10 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Companies connect Vaundro to their own systems without using a person's account, manage every API token
in one place, and stream the audit log to their own security tools.

## Done means

- Service accounts: non-person members of a workspace with a role and API tokens, created by owners;
  they can't sign in to the web app. Shown separately in members lists.
- `/org/tokens`: every token across the organization (who, scope, last used), with revoke.
- Audit streaming: owners add an https endpoint; each new `audit_events` row is sent, signed the same way
  as webhooks (`app/webhooks.py`), with retries. Private-address guard applies.
- Plan feature `audit_streaming` becomes `built=True`.

## Where to work

- `app/auth.py` (account kind), `app/api/deps.py`, members pages, `/org` pages, new `app/audit_stream.py`, `app/billing/__init__.py`, export/import.

Migration: yes, one.

## Tests to add

- A service account can't use web sign-in; token revoke works at once; streamed events are signed and retried; private addresses refused; route access tests.

## Docs to update

- `docs/api.md`, `docs/organization.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

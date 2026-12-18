# Step 21a: Run the end-to-end journeys against the staging copy

Master plan step 21a. Plans: Hosted (test tooling). Wave 1 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

The 11 journeys in `tests/test_journeys.py` and `tests/browser/` run on every pull request against an
in-process server. Make the browser journeys also runnable against a deployed copy (the private staging
service), so a release can be checked on the real deployment before `live` moves.

## Done means

- `VAUNDRO_E2E_BASE_URL` (plus a test account's email and password from env) points `tests/browser` at a
  running server instead of the in-process one; without it nothing changes.
- Journeys that need things staging can't do from a test (reading email, the Polar checkout page, server
  restore) skip with a clear reason in remote mode.
- Remote mode only creates data inside its own throwaway project and deletes it at the end; it never
  touches other workspaces.
- A new workflow `.github/workflows/staging-e2e.yml`, run by hand (`workflow_dispatch`), runs remote mode
  with the URL and account from repository secrets. It never runs on pull requests.
- `docs/releases.md` step 2 says how to run it before a release.

## Where to work

- `tests/browser/conftest.py` (the live-server fixture), `tests/browser/test_browser_journeys.py`
- `.github/workflows/staging-e2e.yml` (new), `docs/releases.md`

Migration: none expected.

## Tests to add

- A unit test that the fixture picks the remote URL when the env var is set and the in-process server
  otherwise. Existing browser tests must still pass unchanged in CI.

## Docs to update

- `docs/releases.md` (how to run it), `CONTRIBUTING.md` (one line).

## Needs Donghwa

- Create a staging test account and add repository secrets `STAGING_E2E_URL`, `STAGING_E2E_EMAIL`,
  `STAGING_E2E_PASSWORD` in GitHub settings. Leave the names in the PR description.

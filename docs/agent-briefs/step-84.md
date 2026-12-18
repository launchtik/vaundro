# Step 84: More importers, with tests

Master plan step 84. Plans: All. Wave 1 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Check the Dovetail CSV importer against real exports, and add importers for other tools' transcript
exports (Fireflies, Grain, Otter, Fathom, tl;dv, Zoom and Google Meet transcripts), each with test files.

## Done means

- Each new format is detected by `app/importers/transcripts.py` or `structured.py`, keeps speakers and
  timestamps, and has at least one test file in `tests/` built from that tool's public documentation or a
  real export.
- Formats not checked against a real export are marked "unverified" in `docs/recorder-formats.md`.
- `HEADER_ALIASES` in `app/importers/dovetail_csv.py` is updated once a real Dovetail export is available.
- No network calls: file import only (API connections are separate work).

## Where to work

- `app/importers/*`, `tests/test_recorders.py` and test fixtures, `docs/recorder-formats.md`.

Migration: none.

## Tests to add

- One test per format and per layout variant, plus a test that an unknown file still gives a clear error.

## Docs to update

- `docs/recorder-formats.md`, `docs/imports.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Real export files (with private content replaced) from Dovetail, Fireflies or Grain if he can get them. Never commit a real customer's text.

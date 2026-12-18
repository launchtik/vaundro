# Step 76: Organization templates

Master plan step 76. Plans: Business. Wave 6 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Business organizations reuse the same set-up across workspaces: project templates (tags, question
templates, report templates) shared by every covered workspace.

## Done means

- Org admins (step 72) save a template from a workspace's tags, question templates and report templates,
  and apply it to any covered workspace or to a new project.
- Applying never deletes or renames what a workspace already has; it adds what's missing.
- Builds on `app/report_templates.py` and the question templates in `app/ai/team.py`.
- New plan feature `org_templates` (Business).

## Where to work

- New `app/org_templates.py` and pages under `/org/templates`, `app/billing/__init__.py`, export/import.

Migration: yes, one.

## Tests to add

- Save and apply round trip; apply twice changes nothing; access as in step 72.

## Docs to update

- `docs/organization.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

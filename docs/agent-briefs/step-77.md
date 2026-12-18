# Step 77: Branded reports and approval before publishing

Master plan step 77. Plans: Business. Wave 7 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Research agencies put a client's logo and colours on reports, and want a reviewer to approve a report
before it's published or shared.

## Done means

- Per workspace (or per report): logo upload (PNG/SVG, size-limited, stored in Postgres), primary colour,
  footer text, used in the PDF (`app/report_pdf.py`), Markdown header and share pages.
- Optional approval: owners turn it on, name reviewers; a report then needs one reviewer's approval
  before "Publish" or a share link works; any later edit sends it back to review. Each step is in the
  report's history and audited.
- Plan features `report_branding` and `report_approval` (Business).

## Where to work

- `app/reports.py`, `app/reports_web.py`, `app/report_pdf.py`, `app/report_shares.py`, `app/share_web.py`, templates, `app/billing/__init__.py`, export/import.

Migration: yes, one.

## Tests to add

- PDF renders with a logo; SVG is sanitised or refused; approval blocks publish and sharing until approved and resets on edit.

## Docs to update

- `docs/reports.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

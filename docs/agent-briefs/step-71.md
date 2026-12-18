# Step 71: Slack notifications, Notion export, Google Drive import, scheduled reports

Master plan step 71. Plans: Team, Business. Wave 3 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Four integrations. Do them as four separate pull requests in this order: 71a Slack, 71b scheduled reports,
71c Notion export, 71d Google Drive import. Each one is useful alone.

## Done means

- 71a Slack: an owner pastes a Slack incoming-webhook address (`https://hooks.slack.com/...` only); chosen
  events (from webhooks and automations) post a short message with a link back to Vaundro. No quote text
  unless the owner ticks it, the same rule as webhooks.
- 71b Scheduled reports: an owner schedules a report's Markdown/PDF to be emailed weekly or monthly to
  workspace members (link to the report, not the content, like scheduled exports).
- 71c Notion export: an owner pastes a Notion internal-integration token and a parent page id; "Export to
  Notion" on a report creates a page with its findings and quotes (Notion API). Token encrypted like AI
  keys (`app/ai/keys.py`), never shown again.
- 71d Google Drive import: import transcript files (docx, txt, vtt) from Drive. Needs a Google OAuth app,
  so build it so it's off until `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` are set.
- Plan feature `integrations` (Team and Business). Private-address guard for outgoing URLs as in
  `app/webhooks.py`. Owner changes audited.

## Where to work

- New `app/integrations/` package (one module per service), pages under `/w/{slug}/integrations`, `app/billing/__init__.py`, export/import for the settings table.

Migration: yes, one (integration settings). Wave 3 shares with step 73, which should add none.

## Tests to add

- Each sender with a faked HTTP transport (never call Slack, Notion or Google for real); the URL and token checks; plan gate; private projects left out.

## Docs to update

- New `docs/integrations.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- 71d: a Google Cloud project with an OAuth client and Google's app verification for the Drive scope.
  Build and merge 71d switched off; it goes on only after Donghwa sets this up.

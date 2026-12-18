# Step 78: Client research portals

Master plan step 78. Plans: Business. Wave 8 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

An agency publishes reports, findings and quotes to a client; the client signs in to a portal that shows
only what was published to them, and can comment.

## Done means

- An owner creates a portal for a client, invites client people by email (portal accounts, not workspace
  members), and publishes chosen reports to it.
- Portal users see only published items: no transcripts, projects, search, AI, API tokens or MCP.
- They can comment on published items; comments reach the workspace's inbox.
- Revoking a portal or an item takes effect at once; every view is logged like report share views.
- Builds on report sharing (`app/report_shares.py`) and comments (`app/comments.py`), and on step 77's
  approval when it's on. New plan feature `client_portals` (Business).

## Where to work

- New `app/portals.py`, `app/portals_web.py`, templates; `app/auth.py` for the portal account type; `app/main.py` routes; export/import.

Migration: yes, one.

## Tests to add

- A portal user can't reach any workspace route, API or MCP (add to the route access tests); revoke works; views logged; comments land in the inbox.

## Docs to update

- New `docs/client-portals.md`; `/security` site text only once built and tested. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing to build it. Whether portal accounts need their own terms of use is a legal question for him.

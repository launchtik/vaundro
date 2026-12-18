# Step 74: Project-level permissions and custom roles

Master plan step 74. Plans: Team, Business (custom roles Business). Wave 4 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Today a member has one role for the whole workspace. Let owners set a different role per project (Team
and Business), and on Business define named custom roles (for example "Researcher": edit transcripts and
highlights but not reports).

## Done means

- A project can override a member's role (viewer, editor) for that project only; private projects keep
  working as they do.
- Business owners create custom roles from a fixed list of permissions; the built-in owner, editor and
  viewer stay.
- Every route still decides access through the shared helpers in `app/api/deps.py` and `app/auth.py`, so
  pages, API, MCP, search, export and AI all follow the new rules. No route checks roles its own way.
- Plan features `project_permissions` (new, Team) and `custom_roles` (`built=True`). A downgrade follows
  the step 12a rules: nothing is exposed; overrides that the new plan doesn't include stop applying in
  the safe direction and the owner is told.

## Where to work

- `app/auth.py`, `app/api/deps.py`, `app/web.py` helpers `_ws`/`_project`, `app/mcp_server.py`, members pages, `app/billing/__init__.py`, export/import.

Migration: yes. Run alone.

## Tests to add

- Extend the route access tests from step 23 (`tests/test_route_access*` or similar) to cover overrides and
  custom roles on every route; downgrade tests next to the step 23a ones.

## Docs to update

- `docs/` page on roles, `docs/hosted-guide.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing. This touches access everywhere, so run it alone in its wave.

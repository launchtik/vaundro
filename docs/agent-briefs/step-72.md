# Step 72: Organization admin for Business

Master plan step 72. Plans: Business. Wave 2 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

A Business subscription covers up to 5 workspaces (`billing.covered_workspace_ids`). Give its payer one
place to see and manage all of them and their members. This is the base for steps 73 to 80.

## Done means

- `/org` lists the covered workspaces, their members and roles, and pending invites, for the payer and for
  people the payer makes organization admins.
- From there: add a person to several workspaces at once, change a role, remove someone from all of
  them, see who is in more than one.
- Organization admins have no access to project content through `/org` itself; they see content only in
  workspaces they are members of.
- Plan feature `org_admin` (already listed, `built=False`) becomes `built=True`.
- Every change calls `audit.record()` in each affected workspace.

## Where to work

- New `app/org.py`, `app/org_web.py`, templates; `app/billing/__init__.py`; `app/auth.py` helpers if needed (don't change `role_in`).

Migration: maybe one (organization admins). Only migration in wave 2.

## Tests to add

- Payer and org admin can use it, others get 404; changes land in each workspace with audit rows; a workspace that leaves the subscription drops off `/org`; private projects untouched.

## Docs to update

- New `docs/organization.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

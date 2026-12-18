# Step 70: Predefined automations

Master plan step 70. Plans: Team, Business. Wave 1 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Owners switch on ready-made automations instead of wiring webhooks themselves: summary on upload,
suggested tags after transcription, notify on an urgent tag, a review task when five interviews share a
theme, the Friday digest, and a notice when a report is published. AI actions run only when switched on
and use the workspace's own key.

## Done means

- A page `/w/{slug}/automations` (owners) with one switch per automation and its settings (which tag is
  urgent, who is notified, the theme threshold, default 5).
- "Summary on upload" and "suggested tags after transcription" reuse the existing AI summary and
  `app/ai/tag_suggest.py`; they never run without a workspace AI key and say so on the page.
- "Notify on urgent tag" and "report published" create inbox notifications (`app/comments.py` notifications)
  and email through `app/notify_email.py` rules.
- "Review task when five interviews share a theme" creates a notification for the chosen person with links
  to the interviews (no new task system).
- "Friday digest" links to the existing digest settings (step 58); don't build a second digest.
- Runs off the same session hooks and background thread pattern as `app/webhooks.py` and
  `app/tag_rules.py`; skipped when `session.info["no_automation"]`.
- New plan feature `automations` (Team and Business) in `app/billing/__init__.py`.
- Owner changes call `audit.record()`.

## Where to work

- New `app/automations.py`, `app/automations_web.py`, a template; hook-up in `app/webhooks.py` or `app/main.py`; `app/billing/__init__.py`; `app/export.py`/`app/workspace_import.py` for the new settings table.

Migration: yes, one (a settings table). Take the next free number; this is the only migration in wave 1.

## Tests to add

- Each automation fires once for the right event and not for others; AI ones don't run without a key or
  when off; viewers and non-members get 403/404 on the page; private projects never leak into
  notifications; the plan gate.

## Docs to update

- New `docs/automations.md`, link from `docs/README.md`. - `CHANGELOG.md` (Unreleased), `docs/feature-inventory.md`, CLAUDE.md layout section for any new module.

## Needs Donghwa

- Nothing.

# Step 81: Open Business checkout

Master plan step 81. Plans: Business. Wave 11 (see README.md).

Read `AGENTS.md` and `CLAUDE.md` first. Work on a new branch from the latest `main`, rebase and rerun
the whole suite before opening the pull request, and don't touch the `live` branch.

## Goal

Business is "Contact us" (`CONTACT_PLANS=business`). When the Business launch package (master plan
appendix C) is complete, let people buy it at checkout.

## Done means

- With `CONTACT_PLANS` empty, Business appears in checkout and Change plan like the other plans (check
  this already works, and test it), and the site's Business button becomes "Start free trial" behind a
  `release.toml` switch, like step 51.
- A check list in the PR description against appendix C, with links to the merged steps.

## Where to work

- `app/billing/`, `site/index.html`, `release.toml`, `docs/hosted.md`.

Migration: none.

## Tests to add

- Checkout and plan change for Business with `CONTACT_PLANS` empty, in the Polar sandbox tests.

## Docs to update

- `docs/hosted.md`, `docs/configuration.md`.

## Needs Donghwa

- His yes, the Railway variable change, the Polar product check, and flipping the site switch.

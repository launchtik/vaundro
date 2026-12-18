# Retention rules

Owners can set how long a workspace keeps its interviews. Interviews older than the period are archived or
deleted, with their highlights, once a day. It is off until an owner sets it.

Where: **Settings > Retention rules** (`/w/{slug}/retention`). Owners only, because the rule covers every
project, private ones included. On the hosted service it is part of the Business plan; every self-hosted
install has it.

## The rule

- **Period**: 1 to 120 months. An interview's age counts from its interview date, or from the day it was
  added when it has no interview date.
- **Archive**: the interview stays, read-only. It is left out of the project's interview list (a link shows
  the archived ones), the interviews API list (`?archived=true` lists them) and search. Its page still opens.
  Adding or changing highlights on it, or editing it, is refused (409). Redaction still works.
  Turning the rule off brings every archived interview back.
- **Delete**: the owners get one email (how many interviews and the date, with a link; never titles or text)
  7 days before. After that the interview goes to the [recycle bin](recycle-bin.md), where an owner can
  restore it until the bin period (`BIN_DAYS`) ends; then it is gone for good. With `BIN_DAYS=0` it is
  deleted at once. Changing or turning off the rule drops pending warnings, so nothing is deleted without a
  fresh one.

The page shows what the next run would do: what it archives, what it deletes, who gets warned, and what is
already announced with its date. A run does exactly that (both use `retention.plan()`).

## How it runs

A background thread in the app checks every hour and runs each rule once a day, under a Postgres advisory
lock so two containers never run it together. A run that fails is tried again the next day and the page
says so. Each run, and each interview it archives or deletes, is in the activity log
(`retention.run`, `retention.archived`, `retention.deleted`; setting it: `workspace.retention_set`,
`workspace.retention_off`).

## When the plan changes

If the plan stops including retention rules, the rule is kept but nothing is archived or deleted, and
pending delete warnings are dropped. If the plan comes back, owners are warned again before anything is
deleted.

## Export and import

`archived_at` is in each interview of a workspace export and is kept on import. The rule itself and its
warnings stay on the server; set the rule again on the new one. Saving the rule as off on the new server
brings archived interviews back.

# Operator dashboard

One private page, at `/ops`, for the person who runs a Vaundro server: revenue, customers and their
usage, getting-started progress, and the server's health. It is for the operator, not for workspace
owners, and it is off unless you turn it on.

## Turning it on

1. Set `OPERATOR_EMAILS` to the email address of your own account (several: separate them with commas).
   On Railway: the web service, Variables, add `OPERATOR_EMAILS`, then let it redeploy.
2. Turn on two-factor sign-in for that account (Account, Two-factor sign-in). The dashboard lists every
   customer, so it doesn't open without it.
3. Open `/ops`, or **Operator dashboard** in the sidebar.

Everyone else, workspace owners included, gets "Page not found" at `/ops`. The public demo never shows
it. Each visit is written to the server's activity log (`vaundro audit`) as "Operator dashboard opened".

## What it shows

- **Needs a look:** open alerts, backup problems, a restore drill that is due, recordings waiting with
  no worker, failed payments, workspaces read-only over a plan limit, and workspaces at 80% or more of
  their transcription hours.
- **Support:** open, late and waiting [support requests](support.md), with a link to the queue at
  `/ops/support`. Late requests also show under Needs a look, and each customer row counts its unresolved
  requests.
- **Revenue** (hosted servers): monthly recurring revenue and the yearly run rate, paying plans, trial
  to paid over 90 days, new and ended plans over 30 days, cancelled plans still paid up, failed
  payments, plans by plan and billing period, founding places used, and the renewals of the next 30 days.
  It is worked out from each plan's list price (the launch price for a founding customer's first
  12 months; a yearly plan counts as a twelfth a month). Amounts actually charged, refunds, upgrades and
  tax are in Polar's dashboard.
- **Costs and margin (estimate):** this month's running costs, revenue and an estimated margin, in
  total and per plan (customers, workspaces, revenue, audio hours, transcription cost, share of fixed
  cost, margin). Fixed costs are the monthly bills you set in `COST_RAILWAY_USD`, `COST_R2_USD`,
  `COST_RESEND_USD`, `COST_SENTRY_USD` and `COST_OTHER_USD` ([configuration.md](configuration.md)),
  split between plans by their share of workspaces. Transcription is the audio hours transcribed since
  the 1st of this month times `COST_TRANSCRIPTION_PER_HOUR_USD` (default $0.04, measured on
  18 December 2026), put on the plan whose subscription paid for each recording. Revenue is the monthly
  recurring figure from Revenue. "No paying plan" holds trials, failed payments and workspaces without a
  plan (on a self-hosted server: every workspace). Nothing set means 0s, not an error.
- **Conversion** (hosted servers): visits to vaundro.com, click-throughs to the app, trials started,
  trials that added an interview of their own, and trials that paid, for the last 7, 30 or 90 days
  and for each of the last eight weeks. See [analytics.md](analytics.md#conversion-funnel-ops) for what
  each count is and what it leaves out.
- **Customers and usage:** each workspace with the email of the person who pays (or its first owner),
  plan status (trial, active, cancelled, payment failed, expired, over a limit), the date its trial or
  plan ends or renews, editors against the plan's limit, viewers, transcription hours this plan month,
  the size of its transcripts, and how many of the four getting-started steps it has done. The newest
  300 workspaces are listed.
- **Server:** database size, transcription workers and recordings in progress, last week's finished
  and failed transcriptions, the nightly copy, the last [restore drill](backups.md#restore-drill),
  alert, [error report](error-reports.md) and email set-up, and the Railway audit copy. With error reports on,
  a button sends a test error report.

## What it never shows

No project, interview, participant, highlight, tag, report or AI text: the page reads billing rows,
counts, sizes, dates and statuses only. The size of a workspace's transcripts is added up by the
database without reading them out. Workspace names and the payer's (or first owner's) email are shown,
because that is who you would write to.

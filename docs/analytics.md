# Launch counts (vaundro.com, the demo and the hosted service only)

Self-hosted Vaundro sends nothing anywhere and counts nothing: the counts on this page are
off unless `DEMO_MODE=true` **and** `USAGE_COUNTS=true`, which only the public demo at
demo.vaundro.com would ever set, or `HOSTED=true`, which only app.vaundro.com sets (and there
only the site's own counts, nothing from inside the app). They exist so the maintainer can see
whether visitors get from the homepage into the demo and do something useful there, and how
many go on to try and buy the hosted service ([conversion funnel](#conversion-funnel-ops)).

Both pieces are off today. The maintainer decided on 14 December 2026 to switch them on at release (step 6 of [release-checklist.md](release-checklist.md#release-day)).

## What is counted

Daily totals only, per event name. Nothing about a person, a browser or a workspace is
kept: no IP address, no user agent, no cookie, no text the visitor typed.

| Event | Where | When |
| --- | --- | --- |
| `site_visit` | vaundro.com | A page was opened from another site, or typed in (a click from one of the site's own pages to another doesn't count) |
| `home_visit` | vaundro.com | The homepage was opened |
| `demo_cta` | vaundro.com | A link to the demo was clicked |
| `github_click` | vaundro.com | A link to GitHub was clicked |
| `install_guide` | vaundro.com | A link to the install guide (Quick start or `docs/installation.md`) was clicked |
| `waitlist_sent` | vaundro.com | The hosted waitlist form was sent (Kit confirms the sign-up itself) |
| `trial_cta` | vaundro.com | A link to the hosted app (sign up, start a trial) was clicked |
| `demo_created` | demo | A visitor started a demo copy |
| `transcript_opened` | demo | A transcript was opened |
| `citation_opened` | demo | A transcript was opened from an AI answer's citation |
| `highlight_saved` | demo | A highlight was saved |
| `tag_applied` | demo | A tag was put on a highlight |
| `sample_question` | demo | One of the prepared AI questions was asked |
| `search` | demo | A search was run (the words searched for are not kept) |
| `report_created` | demo | A research report was started |
| `decision_created` | demo | A decision note was started |
| `comment_added` | demo | A comment or reply was written |
| `report_pdf` | demo | A report was downloaded as PDF |
| `report_markdown` | demo | A report was downloaded as Markdown |

For the demo events there are two numbers a day: `total` (every time it happened) and
`firsts` (demo copies where it happened for the first time). `firsts` divided by the day's
`demo_created` is the share of visitors who reached that step.

To know whether a demo copy already did something, a row of (workspace id, event name) is
kept in `usage_seen`. It is deleted together with the demo copy (within the demo's 24 hours).

Never collected: interview or highlight text, search words, AI questions or answers, API
keys, uploaded files, participant names, email addresses.

## How it works

- Site events: `site/count.js` sends the event name with `navigator.sendBeacon` to every
  `<meta name="vaundro-counter">` on the page: `https://demo.vaundro.com/e` (for `/usage`) and
  `https://app.vaundro.com/e` (for the funnel on `/ops`). The body is the bare event name, at
  most 64 bytes. Unknown names are ignored, the hosted app keeps only the site events above,
  and each site event stops counting at 50,000 a day. The script and its meta tags are only on
  the site when `analytics = true` in `release.toml` (then `python scripts/release.py apply`);
  the two addresses are `counter_url` and `app_counter_url` there.
- Demo events are counted on the server where the action happens (`app/usage.py`).
- Counting never stops a request: a failed write is ignored.
- Rows older than `USAGE_KEEP_DAYS` (default 400, about 13 months) are deleted by the demo's
  cleanup loop, and on the hosted service by the billing loop.

## Page views

Cloudflare Web Analytics, turned on for the vaundro.com Pages project, covers page views,
referrers and countries. It sets no cookie, keeps nothing in the browser, and Cloudflare
keeps about six months of it. It has no custom events, which is why the counts above exist.
Turn it on in Cloudflare: Workers & Pages, the Pages project for vaundro.com, Metrics, Web Analytics,
Enable. It is injected on the next deploy.

## Reading the counts

Set `USAGE_VIEW_PASSWORD` on the demo service, then open `https://demo.vaundro.com/usage`
and sign in with any user name and that password. It shows the last 30 days. Without the
setting the page does not exist.

## Turning it on

1. Cloudflare Web Analytics on the Pages project (above).
2. On the demo's Railway service: `USAGE_COUNTS=true` and `USAGE_VIEW_PASSWORD=<long random
   value>`.
3. In `release.toml`: `analytics = true`, then `python scripts/release.py apply`. This
   adds the counter script to the site and changes the "Cookies and analytics" section of
   `site/privacy.html` to describe both.
4. Merge. The demo's start page already says, when counting is on, that a few actions are
   counted as daily totals.

Turning it off is the reverse; `DELETE FROM usage_counts; DELETE FROM usage_seen;` on the
demo database removes what was kept.

## Onboarding progress (every install, stored with your data)

Separate from the launch counts above, each workspace has one row in
`workspace_onboarding` (migration 0025) with the time it first reached each step of the
getting-started guide: first project, first interview added, first highlight, first AI
question answered, and when the sample project was opened. Database triggers fill it in,
so uploads, imports, the API and transcription all count.

It holds times only: no project or file names, no interview or highlight text, no
questions. The same times can already be read from the data itself; this row keeps them
when a project is deleted later. It stays in this database, is never sent anywhere, and is
deleted with its workspace.

Read it on the server:

```
vaundro onboarding               # how many workspaces reached each step, then each workspace
vaundro onboarding --days 30     # only workspaces made in the last 30 days
```

On the hosted service this shows whether new teams get from sign-up to a first highlight
without help. Workspaces made before 0025 are filled in from their data at the time of the
upgrade.

Migration 0048 adds two more times. `first_own_transcript_at` is the first interview the team
added itself: the six interviews the "Open a sample project" button loads don't count (the
button marks its database transaction, and the trigger skips those rows), while
`first_transcript_at` still counts them for the getting-started sheets. `first_paid_at` is
when a payment for the workspace's plan first went through, from the payments Polar reports
(a later refund doesn't remove it). Both are times only, like the rest of the row.

## Conversion funnel (/ops)

On the hosted service the [operator dashboard](admin-dashboard.md) has a **Conversion** section
with five counts for the last 7, 30 or 90 days, and the same for each of the last eight weeks:

1. visits to vaundro.com (`site_visit`),
2. clicks through to the hosted app (`trial_cta`),
3. free trials started (workspaces made in those days),
4. of those, how many added an interview of their own, and
5. how many paid.

Each step also shows its share of the step before it, with the median number of days from the
trial's start to the first own interview and to the first payment, and how many of the trials
are still running.

Steps 1 and 2 are daily totals with nothing about who did them, so they can't be followed into
the app: they cover the same days as step 3, not the same people. Steps 3 to 5 follow the same
workspaces. Workspaces with an operator (`OPERATOR_EMAILS`) among their members are left out,
so test workspaces don't count. Nothing is sent to another company, no cookie is set, and no
interview, project or file name is read.

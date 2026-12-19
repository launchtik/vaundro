# Hosted mode (paid plans)

Vaundro has one switch for the paid hosted service: `HOSTED`. It is `false` by
default. With it off, a server behaves exactly like any self-hosted install:
no plans, no member limits, no billing pages, and none of the `POLAR_*`
settings are read. The public demo (`DEMO_MODE=true`) is never hosted, even
if `HOSTED=true` is set.

## What hosted mode does

- Every workspace needs a plan. A workspace with no plan, or whose plan has
  ended, is **read-only**: everyone can still sign in, read, search and
  export. Nothing is deleted. Owners can still manage members, billing, the
  AI key, and delete the workspace.
- With `TERMS_URL` and `TERMS_VERSION` set, sign-up asks people to tick a box
  agreeing to the terms, and keeps the version they agreed to. Change
  `TERMS_VERSION` when the terms change, and everyone agrees again on their
  next visit ([configuration.md](configuration.md#terms-at-sign-up)).
- Sign-in with Google, Apple and GitHub shows once each provider's settings are set
  ([configuration.md](configuration.md#sign-in-with-google-apple-and-github)). Callback URLs for the hosted app:
  `https://app.vaundro.com/auth/google/callback`, `https://app.vaundro.com/auth/apple/callback`,
  `https://app.vaundro.com/auth/github/callback`; for the staging copy the same paths on its Railway address.
  Use one Google client and one Apple Services ID for both (add both callback URLs), and a separate GitHub OAuth
  app for each, since a GitHub OAuth app takes one callback URL.
- Nightly encrypted copies of the database go to Cloudflare R2 once the
  `BACKUP_*` settings are set ([backups.md](backups.md#nightly-encrypted-copy-to-r2-or-s3)).
  Keep the age private key off Railway. Watch `/healthz/backup` for `stale`. Do a
  [restore drill](backups.md#restore-drill) after setting it up and about once a month.
- Alerts go to `ALERT_EMAIL` (hello@ on the hosted service): the web app runs the
  checks, the worker watches the web app with `ALERT_WATCH_URL`, and an outside uptime
  monitor watches both ([alerts.md](alerts.md)).
- When email is set up ([email.md](email.md)), owners get an email three
  days before the trial ends and when a payment fails, once each.
- Transcription hours alerts (`hours_alert` in `app/billing/notices.py`): when a
  finished transcription takes the month's hours (or the trial's 2) to 80%, owners
  get one email; when they run out (under a minute left, as uploads count it),
  another, which offers the plan with more hours (trial: any plan; Starter: Team;
  Team: Business; Business: the reset date, add-ons come later). Each goes once per
  plan month and plan, so moving to a bigger plan mid-month can warn again at its own
  80%. On Business every covered workspace's owners are told, one email per person.
  Recorded in `billing_notices` (`hours_80`, `hours_used_up`) and the audit log; a
  problem sending it never loses the transcript. Tests: `tests/test_usage_alerts.py`.
- Workspaces can't point AI at private or local addresses (see
  [ai-providers.md](ai-providers.md), `AI_ALLOW_PRIVATE_URLS`), so a workspace's AI
  setting can't be used to reach the server's own network.
- Plans match the pricing on the site:

  | Plan | Monthly | Launch price | Yearly | Yearly launch price | Workspaces | Editors | Viewers |
  |---|---|---|---|---|---|---|---|
  | Starter | $29 | $19 a month | $290 | $190 first year | 1 | 3 | free, any number |
  | Team | $89 | $59 a month | $890 | $590 first year | 1 | any number | free, any number |
  | Business | $199 | $149 a month | $1,990 | $1,490 first year | up to 5 | any number | free, any number |

  Limits and features by plan (decided 16 Dec 2026). The numbers live in
  `PLANS`; the site's pricing table gets them before hosted plans open.

  | Plan | Transcription | API and MCP requests | Support reply | Features beyond every plan's |
  |---|---|---|---|---|
  | Starter | 10 hours a month | 60 a minute | 3 Korean business days | none |
  | Team | 40 hours a month | 120 a minute | 2 days | log filters and CSV export, private projects, roles on one project |
  | Business | 150 hours a month, shared by its workspaces | 300 a minute | 1 day | Team's, plus organization admin, single sign-on and SCIM, retention rules, audit streaming and alerts, custom roles |
  | Trial | 2 hours | 120 a minute | 2 days | Team's |

  Not all of these features are built yet. `FEATURES` in
  `app/billing/__init__.py` lists them with the plans they belong to, and the
  Billing page only names the ones marked `built`.

  Team's two features are built. When a plan without private projects
  follows one with them, private projects stay private and their people keep
  seeing them, so a plan change never shows anyone more than before. Only
  making a project private and adding people need the feature; taking people
  off and opening a project to the whole workspace never do, even while the
  workspace is read-only because its plan ended.

  The launch price is for founding customers: on a monthly plan they pay it
  for their first 12 months (`LAUNCH_MONTHS`), then the monthly price; on a
  yearly plan they pay it for their first year, then the yearly price. Monthly
  and yearly founding customers count toward the same `LAUNCH_OFFER_LIMIT`. Billing marks those subscriptions "Founding customer"
  (`billing_subscriptions.founding`, migration 0012); the mark stays after the
  12 months and after cancelling.

  Editors are owners and editors. Viewers and viewer invite links don't count
  (`FREE_VIEWERS = True`); turning a viewer into an editor is checked against
  the limit. Limits live in `PLANS` in `app/billing/__init__.py` (keep them in
  step with `site/index.html`). A Business plan covers the
  five oldest workspaces linked to it; the owner adds more from Billing.
- Features that only some plans include are checked in one place:
  `billing.allows(db, ws, "private_projects")` answers yes or no, and
  `billing.require(...)` refuses with a message naming the plans that have
  it (a `402` with `feature` and `plans` on the API, a page or a notice in
  the browser). Both always allow everything when `HOSTED` is off. A plan
  that has ended includes no features; a failed payment that Polar is still
  retrying keeps them. Turning a feature off never makes protected data less
  protected: only new use of it is refused. In templates,
  `{{ plan_note(plan_state, "feature") }}` from `_plan_note.html` shows a
  small "Team plan" or "Business plan" note beside a locked control.
- Transcription hours (`app/billing/usage.py`, migration 0015): each finished
  transcription adds its length to `transcription_usage`, with the workspace
  and the subscription that paid for it. A plan's month runs from the day
  Polar's billing period started (`current_period_start`) and resets on that
  day each month, yearly plans included. A Business plan's workspaces share
  one pool; the trial's 2 hours are the workspace's own use before it had a
  plan. Failed and stopped recordings use nothing, and deleting a project or a
  transcript gives nothing back. Uploads are refused once no time is left, and
  the worker holds a recording longer than what's left before transcribing
  it (the web app can't read a recording's length). A held recording, or one
  that reaches the worker while the workspace is read-only because of its
  plan, is kept with status `held` and a reason, and goes back in the queue by
  itself once it fits (workers check every 5 minutes; migration 0022). It is
  never deleted unless someone removes it, which editors can do even while the
  workspace is read-only. The upload box and Billing
  show "6 of 10 hours used this month". With `HOSTED` off nothing is limited.
- API and MCP requests a minute (`app/billing/ratelimit.py`, migration 0016)
  are counted per API token and clock minute in Postgres (`api_rate_counts`,
  unlogged), so every process serving the API or MCP shares one count. A
  token gets the highest limit among its account's workspaces' plans
  (Starter's with none), cached for a minute and looked up again as soon as
  a plan changes. Over it, the API answers `429`
  with `Retry-After`, and an MCP tool call fails with the same message.
  Browser pages aren't counted. With `HOSTED` off nothing is counted.
- MCP for hosted customers: set `MCP_HTTP=true` on the web app and the MCP
  server answers at `/mcp` with the customer's API token. Tool calls count
  toward the token's requests a minute.
- Over the editor limit (after a downgrade, say) the workspace is read-only
  until someone is made a viewer or removed, or the plan changes. New editor
  invites and invite links are refused while the workspace is full; viewers
  can still join.
- A failed renewal (`past_due`) keeps the workspace working, with a notice,
  while Polar retries. A cancelled plan keeps working until its period ends.
- `HOSTED_TRIAL_DAYS` (default `14`) gives each new workspace a free trial
  with Team limits and no card. When it ends without a plan, the workspace is
  read-only; nothing is deleted. The trial happens in Vaundro, so checkouts
  send `allow_trial: false` and a trial set on a Polar product is ignored.
- An account that pays for a plan that will keep renewing can't be deleted
  until the plan is cancelled. Neither can a workspace whose plan keeps renewing and covers no other
  workspace: its Billing page is the only place to cancel it (`deletion.plan_problem`).

## Plan changes and your data

A subscription change never silently exposes or deletes customer data. Ending
or shrinking a plan only refuses new changes; owners are emailed what changed
and what they can choose (`plan_ended`, `plan_limits` in
`app/billing/notices.py`). `tests/test_billing_lifecycle.py` and
`tests/test_billing_downgrade_choices.py` check each row, and
`tests/test_billing_matrix.py` runs every plan change, monthly and yearly, against a
workspace with one of everything and compares it row for row (also every plan and
interval from trial to expiry, the launch-offer count and Business with five
workspaces). Retention rules stopping with the plan are tested in `tests/test_retention.py`, shared
report links in `tests/test_report_collab.py`.

| Change | What happens |
| --- | --- |
| Checkout started, first payment not through (`incomplete`) | Nothing: the trial, or the plan that ended, goes on as before |
| Trial ends, or the plan ends (`canceled`, `unpaid`, `revoked`) | Read-only. Everyone reads and searches what they could before; owners export, manage members and billing, and can still narrow access to private projects |
| Team (or the trial) to Starter | Private projects stay private and hidden from everyone not on them; people on them keep access. Making projects private or adding people needs Team again; taking people off and opening a project up never needs a plan |
| More editors than the new plan includes (Team to Starter with ten editors) | Read-only until an owner chooses who stays active (Billing, Choose who stays active). The owner choosing and the person who pays always stay. Everyone else becomes a free viewer for now: they keep reading everything they could, private projects included, and get their role back by themselves when the plan has room again. Nobody is removed |
| Business to Team | The plan covers the workspace its payer chose (Billing, Cover this workspace), otherwise the oldest one. The others are read-only with everything kept and exportable, their owners are emailed when the payer moves the plan, and they are writable again on Business |
| Fewer transcription hours | Existing transcripts stay; new recordings wait for next month's hours or a bigger plan |
| Retention rules end | Not built yet. When built, rules stop deleting anything once the plan no longer includes them |
| Team to Starter, for decision notes | Notes stay as they are, owners and Implemented included. Setting an owner, marking Implemented and the new-evidence check need Team again; every other part of a note keeps working |
| Shared reports lose eligibility (Team or Business to Starter, or the plan ends) | Every working link to a report stops at once and stays stopped; the reports themselves are untouched. Owners are emailed how many links stopped. Checked when Polar reports the change, when the payer moves Business coverage, hourly, and whenever someone opens a link or the Share page. Own report templates stay and can still be deleted; making reports from them needs Team again, the built-in ones work on every plan |
| API limits or a member's role go down | Applied on the very next request; tokens keep their scope but the role and plan are checked each time |

## Payments: Polar

Checkout and the customer portal are at Polar (merchant of record). Vaundro
creates a checkout for the plan, and Polar tells Vaundro what happened through
a webhook. The webhook is the only thing that changes a plan, with one
exception: when the payer changes plan, cancels, or undoes a cancel, on Billing,
Vaundro asks Polar's API to do it and applies the subscription Polar sends back
straight away, so the page is right before the webhook arrives.

After paying, Polar sends the owner to `/w/{slug}/billing/welcome`. Until the webhook
has made the plan active, that page says it is confirming and reloads every few seconds
for about a minute; it also asks Polar for the checkout's status, so a failed or
unfinished checkout says that nothing was charged. Without `checkouts:read` on the
token it simply waits for the webhook.

A plan change (**Change plan** on Billing, `/w/{slug}/billing/plan`, payer only)
is `PATCH /v1/subscriptions/{id}` with the new `product_id`. Before the payer
confirms, the page lists what the new plan changes in that workspace: workspaces
that become read-only, editors over the limit, features that stop taking new
changes, shared report links that stop, and hours already used over the new
allowance. Polar settles the difference with its organization's proration
setting (immediate charge or next invoice; a smaller plan leaves a credit on the
customer's Polar balance, not a refund). If the immediate payment fails, Polar
answers with an error, the subscription stays as it was, and Billing says so.
Plan changes are off while a payment has failed or a cancel is pending.
Business is "Contact us" for now (`CONTACT_PLANS=business`): Billing shows a
link to `SALES_EMAIL` instead of a checkout button, and Change plan doesn't
offer it. Subscriptions already on Business keep working and can move down.
To sell Business at checkout (step 81): check the two Business products and their launch
discounts in Polar, set `CONTACT_PLANS` to empty on the Railway service, then set
`business_checkout = true` in `release.toml` (with `paid_plans = true`) so the site's Business
button says "Start free trial". Checkout, the launch offer, yearly billing and Change plan then
treat Business like Starter and Team. The card
and billing address are changed in Polar's portal (**Manage billing**). A cancel always waits
for the end of the paid period; nothing in Vaundro ends a plan early.

Payments (Polar's orders) are kept from the `order.*` webhooks with only what
the list on Billing shows: date, amount, currency, status, the reason (first
payment, renewal, plan change) and the invoice number. Names, addresses and
card details stay at Polar. An invoice is fetched from Polar when the payer
asks for it.

Webhook: `POST /billing/polar/webhook`. Signatures follow the Standard
Webhooks scheme and are checked against `POLAR_WEBHOOK_SECRET`; requests
older than five minutes are refused, each delivery is applied once, and
events that arrive out of order are ignored by `modified_at`.

### Setting it up

1. In Polar (start in the sandbox, `POLAR_SERVER=sandbox`, on the staging copy: [releases.md](releases.md#staging)), create three
   monthly products (Starter $29, Team $89, Business $199) and three yearly
   products (Starter $290, Team $890, Business $1,990). Don't give them a trial.
   The yearly ones are optional: Billing offers yearly plans only when all
   three are set.
   For the launch offer, create three discounts without a code: fixed amount,
   USD, duration "several months", 12 months, each limited to one monthly
   product: Starter $10 off, Team $30 off, Business $50 off. For the yearly
   launch offer, create three more: fixed amount, USD, duration "once", each
   limited to one yearly product: Starter $100 off, Team $300 off, Business
   $500 off. Set each discount's maximum redemptions to the number of founding
   places.
2. Create an organization access token with `checkouts:write`, `checkouts:read`
   (the page after paying),
   `customer_sessions:write`, `subscriptions:write` (changing plan, cancelling
   and undoing a cancel from Billing) and `orders:read` (invoices from Billing).
3. Add a webhook endpoint `https://YOUR_HOST/billing/polar/webhook`, format
   Raw, subscribed to all `subscription.*` and `order.*` events (the orders
   fill the payments list on Billing). Copy its secret.
4. Set on the server (and on the transcription worker, which checks the hours
   left): `HOSTED=true`, `ALLOW_SIGNUP=true`, `BASE_URL`,
   `POLAR_SERVER`, `POLAR_ACCESS_TOKEN`, `POLAR_WEBHOOK_SECRET`,
   `POLAR_PRODUCT_STARTER`, `POLAR_PRODUCT_TEAM`, `POLAR_PRODUCT_BUSINESS`,
   and for yearly plans `POLAR_PRODUCT_STARTER_YEARLY`, `POLAR_PRODUCT_TEAM_YEARLY`,
   `POLAR_PRODUCT_BUSINESS_YEARLY`. For the launch offer set
   `POLAR_LAUNCH_DISCOUNT_STARTER`, `POLAR_LAUNCH_DISCOUNT_TEAM`,
   `POLAR_LAUNCH_DISCOUNT_BUSINESS`, for the yearly launch offer
   `POLAR_LAUNCH_DISCOUNT_STARTER_YEARLY`, `POLAR_LAUNCH_DISCOUNT_TEAM_YEARLY`,
   `POLAR_LAUNCH_DISCOUNT_BUSINESS_YEARLY`, and `LAUNCH_OFFER_LIMIT` (the number
   of founding places, the same as the discounts' maximum redemptions; monthly
   and yearly sign-ups share it). Keep the
   limit in the server's settings only. Once that many subscriptions have used
   the offer, Billing stops showing and applying it. To end the offer, unset the
   discount ids.
   Until the token, webhook secret and monthly products are set, Billing says
   payments aren't set up and offers no checkout.
5. Test billing in the sandbox only. Never test with a real card in
   production: Polar may review the account or block the card. In the
   sandbox (Stripe's test card `4242 4242 4242 4242`, any future date, any
   CVC; nothing moves real money) check: a purchase shows on Billing; a refund;
   a renewal; a failed payment (switch the card to a Stripe test card that
   declines) shows the warning and the email; cancelling at the period end,
   then the end; cancelling and undoing it from Billing; the payment shows
   under Payments and its invoice downloads (Polar needs a billing name and
   address first); changing plan up and down with Change plan on Billing, and
   a plan change whose payment is declined (the plan must stay as it was).
6. In production, with `HOSTED=true`, check only that checkout works, with a
   free product or a 100% discount code. Watch the first real customer's
   payment and its webhooks separately.

Checked in Polar's sandbox on 18 Dec 2026 (master plan step 16): checkout
metadata reaches the subscription, the customer-session field, the webhook
envelope and signatures (Standard Webhooks), `discount_id` in webhooks, replays
(answered "duplicate"), refunds and invoices. Polar's prices are tax-inclusive
there: a $19 Starter nets $17.27 after US sales tax.

When a customer changes plan or interval (in Polar's portal or through the API),
Polar keeps the discount the subscription already has. A launch discount is a
fixed amount off its own plan, so a Starter founding customer ($10 off) who
moves to Team pays $79 a month, not Team's $59 launch price, and one who moves
to a yearly plan gets $10 off the year. Vaundro corrects this: when a founding
subscription's webhook shows a discount other than the launch discount for its
plan and interval, and its 12 launch months aren't over, Vaundro swaps in the
right one through Polar's API (`PATCH /v1/subscriptions/{id}` with
`discount_id`). Polar applies it from the next charge, so the plan-change
charge itself may still use the old discount. Billing shows Polar's own price
(`amount` on the subscription, migration 0039) whenever it differs from the
plan's price. A move from yearly to monthly makes an order with a negative
total, which Billing lists as a credit.

Not checked live, because the sandbox has no way to move time on: a renewal
and a renewal that fails. The tests cover both with Polar's webhook shapes.

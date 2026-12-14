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
- Workspaces can't point AI at private or local addresses (see
  [ai-providers.md](ai-providers.md), `AI_ALLOW_PRIVATE_URLS`), so a workspace's AI
  setting can't be used to reach the server's own network.
- Plans match the pricing on the site:

  | Plan | Price | Workspaces | Editors | Viewers |
  |---|---|---|---|---|
  | Starter | $24 a month | 1 | 3 | free, any number |
  | Team | $69 a month | 1 | any number | free, any number |
  | Business | $149 a month | up to 5 | any number | free, any number |

  Editors are owners and editors. Viewers and viewer invite links don't count
  (`FREE_VIEWERS = True`); turning a viewer into an editor is checked against
  the limit. Limits live in `PLANS` in `app/billing/__init__.py` (keep them in
  step with `site/index.html`). A Business plan covers the
  five oldest workspaces linked to it; the owner adds more from Billing.
- Over the editor limit (after a downgrade, say) the workspace is read-only
  until someone is made a viewer or removed, or the plan changes. New editor
  invites and invite links are refused while the workspace is full; viewers
  can still join.
- A failed renewal (`past_due`) keeps the workspace working, with a notice,
  while Polar retries. A cancelled plan keeps working until its period ends.
- `HOSTED_TRIAL_DAYS` (default `0`) gives new workspaces a trial with Team
  limits.
- An account that pays for a plan that will keep renewing can't be deleted
  until the plan is cancelled. Deleting a workspace does not cancel its plan;
  the settings page says so.

## Payments: Polar

Checkout and the customer portal are at Polar (merchant of record). Vaundro
creates a checkout for the plan, and Polar tells Vaundro what happened through
a webhook. The webhook is the only thing that changes a plan.

Webhook: `POST /billing/polar/webhook`. Signatures follow the Standard
Webhooks scheme and are checked against `POLAR_WEBHOOK_SECRET`; requests
older than five minutes are refused, each delivery is applied once, and
events that arrive out of order are ignored by `modified_at`.

### Setting it up

1. In Polar (start in the sandbox, `POLAR_SERVER=sandbox`), create three
   monthly products: Starter $24, Team $69, Business $149.
2. Create an organization access token with `checkouts:write` and
   `customer_sessions:write`.
3. Add a webhook endpoint `https://YOUR_HOST/billing/polar/webhook`, format
   Raw, subscribed to all `subscription.*` events. Copy its secret.
4. Set on the server: `HOSTED=true`, `ALLOW_SIGNUP=true`, `BASE_URL`,
   `POLAR_SERVER`, `POLAR_ACCESS_TOKEN`, `POLAR_WEBHOOK_SECRET`,
   `POLAR_PRODUCT_STARTER`, `POLAR_PRODUCT_TEAM`, `POLAR_PRODUCT_BUSINESS`.
   Until all of the Polar values are set, Billing says payments aren't set up
   and offers no checkout.
5. Run a test purchase in the sandbox and check the plan shows on Billing.

Built from Polar's public documentation and not yet tested against a real
Polar account: whether checkout metadata reaches the subscription, the
customer-session response field, and the exact webhook envelope.

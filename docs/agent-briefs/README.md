# Briefs for the remaining master-plan steps

One file per master-plan step that still needs code, written for a coding agent (Claude Code on the web,
Codex, or another) that has never seen this project. House rules for every agent are in
[`AGENTS.md`](../../AGENTS.md) at the repository root (Codex reads it; Claude Code reads `CLAUDE.md`, which
points to it).

Status as of 18 December 2026: 65 of the 96 steps are done, 31 are open. 17 of the open steps have a brief
here. The rest are the maintainer's own steps, one step waits for a buyer, and the website redesign comes
last.

## How to hand a brief to an agent

Connect Claude Code (claude.ai/code) or Codex to `launchtik/vaundro`, then paste:

```text
Do docs/agent-briefs/step-70.md. Follow AGENTS.md. Rebase on the latest main, run the whole test suite, then open a pull request.
```

Merge the pull request once its checks pass. Merging to `main` updates staging, the demo and vaundro.com.
To put it on app.vaundro.com, follow [`docs/releases.md`](../releases.md) (`scripts/release_app.py`).

## Waves

Steps in the same wave touch different parts of the app and at most one adds a database migration, so
they can run at the same time. Finish a wave (all merged) before starting the next one. If two steps in
flight both end up adding a migration, the second one renumbers after rebasing (AGENTS.md, "Database
migrations").

1. **Wave 1, before the 7 January launch**: [21a](step-21a.md) end-to-end journeys on staging,
   [51](step-51.md) website update for paid plans (behind a switch), [70](step-70.md) predefined
   automations (the wave's one migration), [84](step-84.md) more importers.
2. **Wave 2**: [72](step-72.md) organization admin (base for the Business steps), [34](step-34.md) costs
   and margin on /ops.
3. **Wave 3**: [71](step-71.md) Slack, Notion, Drive, scheduled reports (four PRs in order; the migration),
   [73](step-73.md) organization usage dashboard.
4. **Wave 4**: [74](step-74.md) project-level permissions and custom roles. Run it alone: it changes
   access checks everywhere.
5. **Waves 5 to 10, one Business step at a time** (each adds a migration):
   [75](step-75.md) retention rules, [76](step-76.md) organization templates, [77](step-77.md) branded
   reports and approval, [78](step-78.md) client portals, [79](step-79.md) security alerts and AI
   governance, [80](step-80.md) service accounts, token management, audit streaming. Step 84 or other
   migration-free work can run beside any of them.
6. **Wave 11**: [81](step-81.md) open Business checkout, once the Business launch package (master plan
   appendix C) is complete and the maintainer says yes.
7. **Wave 12**: [86](step-86.md) add-ons, after step 85 gives real costs and the maintainer sets prices.

## Open steps without a brief

These are the maintainer's own (accounts, money, legal, public posts) or not code:

- 11 Hosted MCP: set `MCP_HTTP=true` on the Railway `vaundro` service.
- 18 Railway Pro: only when a concrete need appears.
- 47 Final legal texts, 48 lawyer review, 49 business registration, 50 Polar production account and payout.
- 52 Switch paid plans on, 53 waitlist email, 54 public launch posts, 55 first two weeks of support.
- 85 Costs and prices from real use (about two weeks after launch), 87 features by demand.
- 82 Single sign-on, SCIM, dedicated hosting and the rest: only when a Business buyer asks.
- 88 Website redesign: last; its sub-phases come from the maintainer, so no brief yet.

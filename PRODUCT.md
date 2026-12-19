# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Product teams who run customer interviews: UX researchers who upload transcripts, highlight and tag what people
said, and write up findings; product managers, designers and founders who drop in to find evidence, read a report
or ask the interviews a question. Workspaces hold a team; roles are owner, editor and viewer. Self-hosters (an
engineer running one container) are a secondary audience. (Inferred from the repository; confirmed by the
maintainer on 19 Dec 2026.)

## Product Purpose

Vaundro is an open-source customer interview repository and a self-hostable Dovetail alternative: upload or
transcribe interviews, highlight and tag quotes, search across every interview, and ask AI questions on the
team's own key, with every answer quoting the transcripts. Success is a team finding the right quote, and how
widely it is shared across participants, in seconds instead of rereading interviews.

## Positioning

Free to self-host (AGPL-3.0), interviews stay on the team's own server, AI runs on the team's own key or a local
model with no AI credits, and a read-only MCP server lets Claude read the research. Evidence is always counted
as highlights · interviews · participants, so one vocal participant never looks like many.

## Operating Context

Used in a desktop browser during synthesis sessions (long stretches of reading, highlighting and tagging), and
in short visits to look something up or share a report. Also used on phones to read. Hierarchy:
workspaces → projects → interviews (transcripts) → highlights → tags; plus AI analysis, reports, decision notes,
collections, comments and an inbox. Hosted at app.vaundro.com, self-hosted with Docker, and a public demo with
made-up interviews.

## Capabilities and Constraints

- Server-rendered Jinja templates and plain forms, no SPA and no Node build; one stylesheet pair
  (`app/static/style.css` layout, `app/static/theme.css` look), small scripts in `app/static/`.
- Must keep working without JavaScript; light and dark modes; keyboard shortcuts (`?` sheet).
- Every page keeps the access rules: viewers never see edit controls.
- Terminology: "interview" and "transcript" both appear; "highlight", "tag", "workspace", "project".
- Many tests assert on markup and some CSS strings; a redesign keeps routes, ids and form actions.

## Brand Commitments

The name "Vaundro" is the only fixed brand asset: the maintainer left the logo mark, colours and type open for
the December 2026 redesign. Plain, specific English copy; no hype. English only in the product.

## Evidence on Hand

Made-up demo interviews in `examples/demo-workspace/` and `examples/sample-interviews/`. No customer
testimonials, logos or usage numbers exist; none may be invented.

## Product Principles

1. The quote is the product: what people said is always one click away and always checkable.
2. Show spread, not just counts: highlights, interviews and participants together.
3. The team owns its data and its AI: never imply a hosted AI or credits.
4. Calm, fast tools for long synthesis sessions over showy dashboards.

## Accessibility & Inclusion

Reviewed against WCAG 2.2 AA (docs/accessibility.md): visible focus everywhere, skip link, reflow at 320 px,
contrast 4.5:1 for text, reduced motion honoured.

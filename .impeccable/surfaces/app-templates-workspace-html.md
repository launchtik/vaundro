---
version: 1
slug: "app-templates-workspace-html"
primary_target: "app/templates/workspace.html"
related_targets: ["app/templates/base.html","app/templates/project.html"]
---

# Surface brief: signed-in app shell, workspace dashboard, project page

Scope: `app/templates/base.html` (sidebar, top bar), `workspace.html` (/w/{slug}), `project.html` (/p/{id}); every other page inherits the shell and `theme.css`.
Mode: Operate. Audience and job: PRODUCT.md. Maintainer's answers (19 Dec 2026): dashboard leads with projects; a project's sections nest under it in the sidebar; must not feel like a generic SaaS template, playful, or dense; keep the cobalt blue and IBM Plex Mono for the interface.

## Direction contract

- THESIS: Vaundro is a printed transcript marked up by a researcher. It refuses the category's white-card-and-stat-tile dashboard; the marks people make on what was said are the only colour besides cobalt.
- OWN-WORLD: White paper ground, a light grey sidebar, near-black ink. Cobalt #1a43d4 only for actions, links and where you are. Tags are translucent highlighter swipes in their own colour, in the user's own case. IBM Plex Mono for the interface, Literata for headings and for what participants said. Ruled tables, hairline rules, no grid, no stamps, no offset shadows, nothing under 12 px.
- STORY: A researcher or PM opens the workspace, sees every project with its interviews, highlights, participants and top tags in one ruled table, opens one from the sidebar, and moves between its sections without backtracking.
- FIRST VIEWPORT: Sidebar (workspace switcher; Home, Search, Inbox, Ask AI; projects with the open one's sections nested; Settings; account and Help in the footer). Main: workspace name in Literata, one counts line, then the projects table; "New project" as the one cobalt button at top right.
- FORM: grounded candidate 1 of 7 (Marked transcript, IMPECCABLE'S PICK), seed:77262ae103d46e00; steered by the maintainer: keep cobalt and Plex Mono.
- FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"

## Open decisions

- Settings page sections (AI moves there from the workspace page): later pass.

## Decisions after the direction round (19 Dec 2026)
- The user asked for a card-based look over the ruled, text-led one. Chosen layout: "Floating panels"
  (mocks/decision/cards-float.png). The sidebar is a white card floating on a warm grey ground (#f3f3f0) and keeps
  the project sections nested. Content sits in white cards (12px radius, 1px #e3e3de border, soft shadow, no offset
  shadow). A right column holds the Inbox, Ask AI and Top tags cards. Project cards are full width, with a tag-mix
  strip on top and the newest highlight beside the counts.
- The Workspace group in the sidebar holds Members, Collections and "All tools", which opens a page of tool cards
  grouped as People and plan, Research, Records and safety, and Set-up (mocks/decision/float-tools.png).
- Project page: option B. One wide card per interview (name, role and date, best quote, highlight count) and a
  dashed drop card; the right column holds Ask these interviews, Tags and Recent work (mocks/decision/float-project-b.png).
- Unchanged: cobalt #1a43d4, IBM Plex Mono for the interface, Literata for headings and quotes, highlighter swipes,
  and a 12px text floor. Tags show as filled chips in their own colour.

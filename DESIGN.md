---
name: Vaundro
description: Open-source customer interview repository. Floating panels, dark (Graphite) by default.
colors:
  ground: "#111113"
  ink: "#ececef"
  muted: "#9c9ca6"
  line: "#2d2d34"
  card: "#1b1b1f"
  soft: "#24242a"
  cobalt: "#8aa2ff"
  cobalt-soft: "#232a4a"
  tag-yellow: "#e2b203"
  ground-light: "#f3f3f0"
  ink-light: "#16161a"
  card-light: "#ffffff"
  cobalt-light: "#1a43d4"
typography:
  display:
    fontFamily: "Literata, Georgia, serif"
    fontSize: "clamp(1.75rem, 2.6vw, 2.2rem)"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Literata, Georgia, serif"
    fontSize: "1.15rem"
    fontWeight: 600
  quote:
    fontFamily: "Literata, Georgia, serif"
    fontSize: "1.05rem"
    fontWeight: 400
  body:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "14.5px"
    fontWeight: 400
  label:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "0.75rem"
    fontWeight: 600
rounded:
  chip: "5px"
  md: "8px"
  lg: "12px"
components:
  card:
    backgroundColor: "{colors.card}"
    rounded: "{rounded.lg}"
    padding: "1.05rem 1.2rem 1.15rem"
  sidebar:
    backgroundColor: "{colors.card}"
    rounded: "{rounded.lg}"
    width: "264px"
  button-primary:
    backgroundColor: "{colors.cobalt}"
    textColor: "{colors.ground}"
    rounded: "{rounded.md}"
  button-secondary:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
  chip:
    backgroundColor: "{colors.tag-yellow}"
    textColor: "{colors.ink}"
    rounded: "{rounded.chip}"
---

# Design

Source of truth for values: `app/static/theme.css` (look) and `app/static/style.css` (layout). Decisions behind
this direction: `.impeccable/surfaces/app-templates-workspace-html.md` (chosen 19 Dec 2026).

## Overview

"Floating panels": cards with soft shadows on a plain ground, a floating sidebar, and the research itself
(quotes, tags, counts) on the cards. Light mode (white cards on warm grey) is the default (since 19 Dec 2026) and is
what paper always gets; dark mode ("Graphite", neutral grey-black) is one click away in the sidebar footer. Operate mode: calm, scannable, professional. Avoid the generic SaaS
template look, anything playful, and density for its own sake.

## Colors

- Cobalt is the only accent: `#8aa2ff` in dark, `#1a43d4` in light. Links, primary buttons, the current sidebar
  item, highlights in transcripts.
- Tags default to yellow (`--tag`) when the tag has no colour; a tag's own colour (`--c`) replaces it. Chips are
  filled at 24% over the card, never outlined.
- The default `:root` tokens are dark; `:root[data-mode=light]` and `@media print` swap in the light ones, and
  `base.html` renders `<html data-mode="light">`, so light is what a page gets. A browser that chose dark keeps it
  (`localStorage` `vaundro:mode`); `side-head.js` removes the attribute in `<head>` so a page never flashes the
  other mode. Each mode sets its own `--danger` and `--warn` (tests check 4.5:1 on its grounds).

## Typography

IBM Plex Mono for the interface and numbers; Literata for headings, leads and quotes. No text below 12px (.75rem).

## Layout

- Sidebar fixed 12px from the edges, 264px wide (56px folded); below 1101px it slides in from the left.
- Sidebar order: workspace switcher, Home/Search/Inbox/Ask AI, Projects (the open project shows its sections
  nested), Workspace (Members, Collections, All tools), then help and the account at the foot.
- Pages that hold many settings links go on `/w/{slug}/tools` as cards in groups, not in the sidebar.
- Workspace home: project cards (tag strip, title, counts, newest quote) beside a 320px rail of cards.
- Project page: one wide card per interview (title, participant and date, first highlight, count) beside a rail.

## Elevation & Depth

Two shadows only: `--shadow` for resting cards and the sidebar, `--shadow-pop` for menus, sheets and the phone
sidebar. No hard offset shadows.

## Motion

Movement says what changed and keeps people in place; it never makes them wait. Rules in `theme.css` ("Motion"),
behaviour in `motion.js`, `accordion.js` and `side-head.js`.

- Feedback starts in the same frame and nothing runs past ~350 ms. Only transform, opacity, clip-path and filter move.
- Buttons shrink to .96 on press and spring back. Segmented switches slide one pill. Boxes (`<details>`) grow open in
  place. Notices wipe in and pulse once. "Copied" blurs in. The fold arrow and the mode icons turn, never swap.
- Pages slide 14px: from the right going on, from the left going back (Back, a breadcrumb, Previous interview). A page
  that reloads itself after a save or delete doesn't slide; only the cards that changed move (`--vt` names them).
- Deletes say Undo (a signed link to the bin entry); the card comes back where it was.
- Dialogs and the phone sidebar dim the page with `--dim`.
- Desktop only, and only on the page's main button (`data-magnetic`, at most 6px) and dashboard cards (a soft light under
  the pointer).
- What people use all day stays still: sidebar links, chips, table rows, typing.
- A transition, not a keyframe, for anything a person can change mid-way, so it turns round from where it is. Page
  slides let clicks through (`::view-transition { pointer-events: none }`).
- Reduced motion stops all of it.

## Shapes

Radius 12px for cards and the sidebar, 8px for buttons and fields, 5px for chips.

## Components

- Cards: `.card` / `.card.pad`; a whole card opens through its `.card-link`. Never nest a card in a card.
- Icons: SVG symbols in `app/static/icons.svg`, used through the `icon()` macro in `_icons.html`. No unicode glyphs.
- Drawings: outline spot drawings for empty pages in `app/static/art/` (WebP, transparent), placed with the `art()` macro
  in `_art.html` inside `.empty`, decorative (`alt=""`); the words beside them carry the meaning. The sign-in pages
  use `app/static/art/sign-in.webp`, a faint blueprint, in dark mode only.
- Counts of evidence always show highlights · interviews · participants together (`app/spread.py`).

## Do's and Don'ts

- Do use full borders or a tint to mark state; don't put a coloured stripe down one side of a rounded box.
- Don't add eyebrow labels in capitals above headings.
- Do respect `prefers-reduced-motion` for every transition.

## Marketing site (site/)

The public site at vaundro.com shares the app's dark cobalt, IBM Plex Mono and Literata, with more room
and motion (Persuade mode). Details and file names: docs/website.md.

- Photography carries the mood: dark desk scenes lit by one warm lamp, the blue highlighter as the brand mark.
  Images are made for the site; never bend a layout to fit an old picture.
- Headlines are big Literata (the hero about 92px). Copy is short: one line under a headline, not a paragraph.
- Motion follows the scroll and never takes it over: no snapping, no stops, no scroll-jacking.
  Pinned stages (hero, card deck, demo screens) move only with scroll progress.
- Subpages: the title is underlined with the highlighter stroke; long pages put their contents on a rail
  that inks down as you read. Legal pages use one plain reading column.
- No quotes styled as testimonials, no made-up names before the product has been explained.

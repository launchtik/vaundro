---
name: Vaundro
description: Open-source customer interview repository. Floating panels on a warm grey ground.
colors:
  ground: "#f3f3f0"
  ink: "#16161a"
  muted: "#5c5c64"
  line: "#e3e3de"
  card: "#ffffff"
  soft: "#f0f0ec"
  cobalt: "#1a43d4"
  cobalt-soft: "#e8edfd"
  tag-yellow: "#e2b203"
  ground-dark: "#0f1116"
  card-dark: "#181b24"
  cobalt-dark: "#86a0ff"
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
    textColor: "{colors.card}"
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

"Floating panels": white cards with soft shadows on a warm grey ground, a floating sidebar, and the research
itself (quotes, tags, counts) on the cards. Operate mode: calm, scannable, professional. Avoid the generic SaaS
template look, anything playful, and density for its own sake.

## Colors

- Cobalt `#1a43d4` is the only accent: links, primary buttons, the current sidebar item, highlights in transcripts.
- Tags default to yellow (`--tag`) when the tag has no colour; a tag's own colour (`--c`) replaces it. Chips are
  filled at 24% over the card, never outlined.
- Dark mode swaps the tokens in the same file (`prefers-color-scheme` and `[data-theme=dark]`).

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

## Shapes

Radius 12px for cards and the sidebar, 8px for buttons and fields, 5px for chips.

## Components

- Cards: `.card` / `.card.pad`; a whole card opens through its `.card-link`. Never nest a card in a card.
- Icons: SVG symbols in `app/static/icons.svg`, used through the `icon()` macro in `_icons.html`. No unicode glyphs.
- Counts of evidence always show highlights · interviews · participants together (`app/spread.py`).

## Do's and Don'ts

- Do use full borders or a tint to mark state; don't put a coloured stripe down one side of a rounded box.
- Don't add eyebrow labels in capitals above headings.
- Do respect `prefers-reduced-motion` for every transition.

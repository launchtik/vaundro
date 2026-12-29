# Website (vaundro.com)

Notes for the static site in `site/`. They live here, outside `site/`, because Cloudflare Pages
publishes every file in that folder. File names below are relative to `site/`.

The static website: `index.html` and `style.css`,
plus `dovetail-alternative.html`, `vs-condens-aurelius.html`, `vs-marvin.html` and `open-source-dovetail-alternatives.html` (honest comparisons with
Dovetail, Condens, Aurelius and Marvin, and with the open-source Taguette and QualCoder;
`dovetail-ai-credits.html` and `migrate-from-dovetail.html` explain Dovetail's AI credits and how to move a project from Dovetail; recheck their facts against each company's own pages before
each launch post, and update the date on each), the use-case pages `self-hosted-qualitative-research-software.html`, `customer-interview-analysis-software.html`, `free-ux-research-repository.html`, `self-hosted-interview-transcription.html` and `mcp-user-research.html` (claims from `docs/feature-inventory.md`, `docs/transcription.md` and `docs/mcp.md`), the privacy pages `on-premise-research-repository.html` and `redact-interview-data-before-ai.html` (claims from `docs/feature-inventory.md`, `docs/redaction.md`, `docs/retention.md`, `docs/backups.md` and the security and data pages; no compliance claims), and the trust pages `security.html`,
`data.html`, `about.html` and `roadmap.html`, the "Get Vaundro" page `get.html` (where the demo
bar and the end of the demo's "Start here" sheet send people: self-host or the hosted plans), the waitlist privacy notice `privacy.html` (the waitlist closed on 19 Dec 2026; the notice stays until the Kit list is deleted, by 6 Feb 2027) and
`404.html` (styled by `pages.css` on top of `style.css`;
every claim on them comes from `docs/feature-inventory.md` and the code, so update them
together), and `.well-known/security.txt` (renew its `Expires` date within a year),
no build step and no external scripts, fonts or trackers (`home.js`, `pages.js`, `smooth-scroll.js` and the fonts are local files).
From release day, Cloudflare Web Analytics and `count.js` count visits without cookies
(`analytics` in `release.toml`, [docs/analytics.md](analytics.md)).

The home page runs in this order: hero (the highlighter photo and the headline), the explainer
film ("From interview to answer"), What Vaundro does (four steps, each shown as cards drawn
from the demo's Larder interviews), then a section each for ownership, moving from Dovetail and
asking an assistant, pricing, questions,
and the closing photo (`#waitlist`, the old anchor, kept so old links still land). Every claim on it should match
`docs/feature-inventory.md`; change both together.

Meant to be served at https://vaundro.com from Cloudflare Pages (the domain's DNS is on
Cloudflare). The hosted app itself runs on Railway at https://app.vaundro.com. Both are live;
the hosted plans open on 7 January 2027.

The `paid_plans` switch in `release.toml` controls the homepage and the comparison pages.
While false, the plan buttons open the demo and the page says hosted plans open on 7 January 2027 (there is no waitlist since 19 Dec 2026). When true, Starter and Team link to
https://app.vaundro.com/signup and Business links to hello@vaundro.com; with `business_checkout = true` too,
Business also says "Start free trial" (turn it on only after `CONTACT_PLANS` is empty on the hosted app). Keep the monthly
hours in the cards and tables aligned with `PLANS` in `app/billing/__init__.py`. Business
shares its hours across workspaces. The trial has its own allowance in `TRIAL`.
The switch only changes website copy and links. See the [release checklist](release-checklist.md)
for when to enable it.

Cloudflare Pages settings, if the project is connected to this repository: no framework,
no build command, build output directory `site`, production branch `main`. Every push to
`main` then republishes the page. With a direct upload instead, upload this folder again
after each change. Add `vaundro.com` (and `www.vaundro.com`, redirected to it) under the
Pages project's Custom domains.

Before publishing:

1. Done 13 Dec 2026, undone 19 Dec 2026: the waitlist form (Kit) was removed at the maintainer's
   request. Nothing on the site collects email addresses now.
2. Done 14 Dec 2026: plan names, prices and limits are decided (HTML comment above the plans,
   and `PLANS` in `app/billing/__init__.py`; change both together).
3. Done 15 Dec 2026: the waitlist privacy notice `privacy.html` is final (no draft banner,
   no business details). The lawyer approved the legal texts on 18 Dec 2026; see
   `docs/legal/`.
4. Everything that changes on release day (GitHub and install links, the Railway button,
   "before its first public release" wording, the analytics script) sits in marked blocks
   switched from one file, `release.toml` at the top of the repository. Change a value there
   and run `python scripts/release.py apply`; `python scripts/release.py list` shows every
   block. Don't edit a block's comment markers by hand: the tests fail if a page doesn't match
   `release.toml`. See `docs/release-checklist.md`.

The documentation at `/docs` (`docs/*.html`, styled by `docs/docs.css` on top of `style.css` and
`pages.css`) is built from the guides in the repository's `docs/` folder by `python3 scripts/build_docs_pages.py`
(needs `pip install markdown`): one page a guide, grouped as `docs/README.md` lists them, with the header and
footer copied from `security.html`. It also writes the docs block in `sitemap.xml` and the Documentation
section of `llms.txt`. Run it and commit after changing a guide, `docs/README.md`, or `security.html`'s header
or footer; `tests/test_docs_site.py` fails until you do. The maintainer-only guides listed in `INTERNAL` at the top
of the script, `docs/agent-briefs/` and `docs/legal/` stay off the site.

Links between pages use the clean addresses Cloudflare Pages serves (`/security`, not
`security.html`), so preview with `npx wrangler pages dev site`; `python -m http.server -d site 8080`
shows each page, but its links to other pages need `.html` added by hand.

## Look

Dark first, in the app's cobalt with IBM Plex Mono and Literata (DESIGN.md). Fonts are
self-hosted in `fonts/` (see `fonts/README.md`). Photos are made for the site and kept in
`img/`: the hero is three layers of one 1672x941 picture (`hero-desk.webp`, `hero-stroke.webp`,
`hero-pen.webp`, transparent where empty) plus `hero-phone.webp`, one upright picture with the
pen and stroke already in it; `closing-room.webp` is the closing photo; `stroke-mark.webp` (the
stroke cut out) underlines the subpages' titles. `og.png` (the 1200x630 link preview on every page) is
rendered from `scripts/og-image.html`, which uses these photos and fonts; the command is at its top.

## Demo cards and film

The home page has no app screenshots. "What Vaundro does" shows each step as cards built in
HTML from the demo's real data (names, quotes, times, tag counts and the prepared answer in
`examples/demo-workspace/01-larder-cancellations`); if the demo data changes, change them too.
`img/vaundro-explainer.mp4`/`.webm` (with `vaundro-explainer-poster.webp`) is the 18-second
explainer, made from a GIF with ffmpeg (H.264 and VP9, 1600px, 20 fps); keep it under 1 MB.

## Scroll stages

`home.js` (home page only) runs one requestAnimationFrame loop; each stage reads its own
scroll progress and sets styles directly. Its header comment lists the stages:
- Hero: pinned for one screen of scrolling. The pen draws the stroke along the paper and
  lifts, then the headline's words scatter and the room goes dark. Phones show the upright
  photo still.
- The explainer film tilts up as it arrives, plays only while on screen and has a pause button.
- What Vaundro does: each step's set of cards wipes in and lands as the step is read, the step
  cards are dealt in, and a rail inks itself down beside them.
- The three sections after it share one thread that carries on from that rail and draws to the
  reading line, with a knot at each heading. In them a recording goes into your server and is
  deleted, the import formats line up, and the assistant's answer writes itself.
- Plans spread out of a pile, the closing photo moves at its own depth.
Scrolling itself is never taken over: no snapping or stops.

`pages.js` (every other page with contents): on Security, Data, About and Roadmap the
contents sit on a rail that inks down as you read, with a dot at the section in view.

Without JavaScript, or with "reduce motion" on, `<html>` never gets `.js-stage`: every
section lies flat, the hero shows the finished stroke, the film waits for its play button,
and nothing moves by itself.

## English and Korean (/en/, /ko/)

The pages above stay the one source; visitors get copies of them under `/en/` (and `/ko/` once a page is
translated), and `_redirects` sends the old addresses (`/about`, `/docs/faq`) there. After changing any page,
guide or the language button's style (`i18n.css`), and after `build_docs_pages.py`, `build_site_footer.py` or
`release.py apply`, run `python3 scripts/build_i18n.py` last and commit what it writes (`site/en/`, `site/ko/`,
`_redirects`, `sitemap.xml`, `llms.txt`, `i18n/en.json`); `tests/test_i18n_site.py` fails until you do.

Every piece of page text is one entry in `i18n/en.json`, keyed by a hash of its English. The Korean is the
maintainer's own translation (ChatGPT), never written by an agent: `python3 scripts/build_i18n.py export DIR`
writes the entries still without Korean as chunk files, and `python3 scripts/build_i18n.py import FILE...` checks
the translated chunks (same keys, same tags, links, code and addresses) and adds them to `i18n/ko.json`. A page gets
its `/ko/` copy, hreflang tags and the EN / KO button only when every entry on it has Korean; changed English drops
that page back to English only until its new entries are translated. Words for scripts sit in the page as
`data-t-*` attributes (the film button, the Dovetail converter) so they are translated too; `translate="no"`
keeps an element as it is. `404.html` and the legal pages stay at the root in English (the legal texts have their
own Korean copies at `/ko/terms` and `/ko/privacy-policy`).

`vaundro.com/` itself serves the English home (`site/en/index.html`, a `200` rewrite in `_redirects`), whose
canonical and hreflang tags name `https://vaundro.com/`, so search engines list the bare domain. A small script on
that page opens `/ko/` for a visitor who last picked KO with the language button, or whose browser lists Korean
before English; crawlers, browsers without JavaScript and everyone else stay on English. `site/i18n.js` remembers
the button choice in localStorage (no cookie). Other addresses are never redirected by language.

Korean pages use Hahmlet for headings and IBM Plex Sans KR for other text, self-hosted under `site/fonts/ko/`
(Fontsource subsets, SIL OFL 1.1). `site/fonts/ko/fonts.css` is linked from /ko/ pages only; the font rules are in
`site/i18n.css`.

## Cache busting

The pages load `style.css`, `pages.css`, `smooth-scroll.js`, and `home.js` (home page) or `pages.js` (other pages), each with a `?v=` version. After changing any of those files, update the version in every HTML page so browsers that saved the old file fetch the new one:

```sh
v=$(cat style.css pages.css smooth-scroll.js home.js pages.js | sha256sum | cut -c1-8)
sed -i -E "s/\?v=[0-9a-f]+/?v=$v/g" *.html ko/*.html
```

The footer is one block, kept in `index.html` between the `footer:start` and `footer:end`
comments. Edit it there, then run `python3 scripts/build_site_footer.py` to copy it to every other
page (a page's own source and trademark notes sit below the block and are kept). A new page gets
the block by copying the footer of an existing page; the tests fail if any page's copy differs.

`_headers` tells browsers to check with Cloudflare before reusing a saved copy.

The two free tools, `dovetail-export-converter.html` and `research-repository-pricing.html`, also load
`tools.css` with its own `?v=` (its sha256, first 8 characters; set it by hand in the two pages), so changing it doesn't touch other
pages; `docs/docs.css` gets its own `?v=` from `scripts/build_docs_pages.py` the same way. The converter `dovetail-convert.js` has no `?v=`; `_headers` makes browsers check for a newer copy. The converter runs only in the browser and
mirrors `HEADER_ALIASES` from `app/importers/dovetail_csv.py` (`tests/test_dovetail_converter.py` keeps them
equal). The price comparison's figures are dated: recheck each vendor's page and change the date together.

## Search engines

`robots.txt` lets every crawler in and points to `sitemap.xml`. The sitemap lists the
public pages (home, Get Vaundro, the two comparison pages and the four trust pages); `privacy.html` and `404.html` are `noindex` and left out.
`404.html` is what Cloudflare Pages shows, with a 404 status, for any address that doesn't exist
(without it, unknown addresses showed the home page). It uses root paths (`/style.css`, `/`)
because it can be served at any depth; keep its `?v=` in step with the other pages.
The home page and the two comparison pages carry schema.org data in a `<script type="application/ld+json">`
block in `<head>` (a `SoftwareApplication` with the id `https://vaundro.com/#software`; the comparison pages
point to it). It repeats facts the page states (license, prices, features), so change it with them. Under
the hero, a plain-text facts table (`.facts`) gives the key facts in words that search engines and AI
assistants can quote; every value in it is stated elsewhere on the site.
`llms.txt` (the [llms.txt](https://llmstxt.org) format) is a Markdown summary for AI assistants: key facts,
prices and links to the public pages and docs. It is plain text with no release blocks, so change it by hand
when a price, a plan or a public page changes (for example when `business_checkout` turns on).
When you add a public page, add it to `sitemap.xml` with a `<link rel="canonical">` in its
`<head>`, and update `<lastmod>` on a page when its content changes.

### Logo and site name in Google results

Google shows a site's favicon and name next to its results. Every page links the same icon in four
forms, all drawn from `favicon.svg` (the blue square with a V cut out): `favicon.ico` (16, 32 and 48px,
also the file Google fetches from the root if a page links nothing), `favicon.svg`, `icon-192.png` (Google
wants a square of at least 48px, ideally a multiple of 48) and `apple-touch-icon.png` (180px on white,
for iPhone home screens). `icon-512.png` is the logo in the home page's `Organization` entry. If the logo
changes, redraw all five and keep them square. The home page's schema.org graph also has a `WebSite`
entry named "Vaundro", which is what Google uses for the site name; keep it the same as `og:site_name`.
The `Organization` entry carries only the name, address, logo and GitHub link: no people or contact details.
Google picks these up on its next crawl, which can take days to weeks; the links under a result
(sitelinks) are chosen by Google alone and no markup turns them on.

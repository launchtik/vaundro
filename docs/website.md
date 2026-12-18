# Website (vaundro.com)

Notes for the static site in `site/`. They live here, outside `site/`, because Cloudflare Pages
publishes every file in that folder. File names below are relative to `site/`.

The static website, with the hosted Vaundro waitlist: `index.html` and `style.css`,
plus `dovetail-alternative.html` and `vs-condens-aurelius.html` (honest comparisons with
Dovetail, Condens and Aurelius; recheck their facts against each company's own pages before
each launch post, and update the date on each), and the trust pages `security.html`,
`data.html`, `about.html` and `roadmap.html`, the "Get Vaundro" page `get.html` (where the demo
bar and the end of the demo's "Start here" sheet send people: self-host or the hosted waitlist), the waitlist privacy notice `privacy.html` and
`404.html` (styled by `pages.css` on top of `style.css`;
every claim on them comes from `docs/feature-inventory.md` and the code, so update them
together), and `.well-known/security.txt` (renew its `Expires` date within a year),
no build step and no external scripts, fonts or trackers (`objects.js`, `home.js`, `connectors.js` and the fonts are local files).
From release day, Cloudflare Web Analytics and `count.js` count visits without cookies
(`analytics` in `release.toml`, [docs/analytics.md](analytics.md)).

The home page runs in this order: hero, how it works (four steps on the demo's Larder
interviews, each with a real screen of the app), AI analysis, privacy, imports and Dovetail
migration, MCP and API, pricing, questions, and the waitlist. Every claim on it should match
`docs/feature-inventory.md`; change both together.

Meant to be served at https://vaundro.com from Cloudflare Pages (the domain's DNS is on
Cloudflare). The hosted app itself runs on Railway at https://app.vaundro.com. Both are live;
the hosted plans open on 7 January 2027.

The `paid_plans` switch in `release.toml` controls the homepage and both comparison pages.
While false, visitors see the waitlist. When true, Starter and Team link to
https://app.vaundro.com/signup and Business links to hello@vaundro.com. Keep the monthly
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

1. Done 13 Dec 2026: the form posts to Kit (`https://app.kit.com/forms/10326813/subscriptions`,
   in both `action` and `data-endpoint` on the form in `index.html`). To switch services, put
   the new URL in both places.
   The script recognises three services from the URL and sends each the field names it
   expects; any other URL keeps the "The waitlist isn't open yet" notice and sends nothing.

   | Service | URL to paste | How it sends | Set up in the service |
   |---|---|---|---|
   | Kit | `https://app.kit.com/forms/FORM_ID/subscriptions` | Normal form post with the names in the HTML (`email_address`, `fields[...]`) | Make a form; turn on double opt-in (incentive email); add custom fields `team_size`, `current_tool`, `waitlist_consent`; check where Kit sends people after they sign up |
   | Buttondown | `https://buttondown.com/api/emails/embed-subscribe/USERNAME` | Normal form post with `embed=1`; extra answers as `metadata__...` | Double opt-in is on by default; keep it on |
   | Formspree | `https://formspree.io/f/FORM_ID` | `fetch` with `Accept: application/json`, names unchanged | Collects sign-ups only; the launch email and unsubscribe link need another tool |

   Kit and Buttondown open their own confirmation page after sending (Buttondown may
   ask for a check first, so it can't be sent with `fetch`). Without JavaScript the
   form posts the names written in the HTML, which are Kit's.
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

Preview locally with `python -m http.server -d site 8080` and open
http://localhost:8080.

## Look and moving objects

The page uses the app's "Blueprint" look (cobalt grid, IBM Plex Mono, Literata).
Fonts are self-hosted in `fonts/` (see `fonts/README.md`). `objects.js` draws the
moving parts: the self-highlighting sample interview in the first screen (`#stage`),
the quote cards visitors can throw (`#quotes`, on no page at the moment), and the faint drafting tools and grid
points behind the page (`#backdrop`, strength set by `--backdrop` in `style.css`).
Quotes come from `examples/sample-interviews/`. All of it is decorative, hidden from
screen readers, and drawn still when the visitor has "reduce motion" turned on.

## Screenshots and the home page's moving parts

`img/` holds real screenshots of the app, taken from a demo instance by
`scripts/site_screenshots.py` (see its docstring): project, transcript, search and an AI
answer, each in light and dark, at 1x and 2x, plus a phone-width version for screens under
600px. Retake them whenever the app's pages change, and check each `alt` text still
describes what's shown.

`home.js` (home page only):
- Each section fills the screen below the top bar, one straight after the other (`--gap`
  in style.css is 0 for now). Going down, the page stops at every section; going up is
  plain, free scrolling. With a mouse or trackpad the page follows the wheel, but each scroll down goes at most to the
  next section and stops there; the rest of that swipe (trackpad momentum, more notches
  without a pause) is ignored, so it lands once and stays still. A new swipe goes on to
  the next. A scroll down that stops part way close to a section (within a fifth of the screen) eases there; further away it stays put, and the next scroll down still stops at the next section. Page Down,
  Space and the down arrow go one section; a section taller than the screen scrolls
  freely inside. Touch screens use the browser's proximity snapping (only near a section's place), only going down, and a flick down is held at the next section. On a wide screen the
  How it works screenshots stay still: each holds for most of its step, then they cross-fade
  quickly a little past halfway to the next. Where the browser
  supports scroll-driven animations, content fades in and out with the scroll position.
- After the hero, short round-ended gray lines slide in on the middle of the left edge, one
  per section, with the section names beside them; the one in view is longer, thicker and
  darker. Each is a link to its section. Below 1480px wide the names would cover the text,
  so they show only while the pointer is over the lines; phones get thin lines only.
- On a wide screen each "How it works" step gets its own screen and the app screen beside it
  changes with it; on a phone the steps are cards to swipe.
- The AI answer's quotes are checked off one by one, the privacy diagram's packets move, and
  the MCP conversation plays once. Any screen opens full size when clicked (with the normal cursor, no zoom sign);
  on phones the link opens the image itself instead, so pinch zoom works (`home.js` skips the dialog below 641px).

`connectors.js` (home page only): small hand-drawn touches in the page's blue. A dotted
thread runs between the How it works steps (down the steps column on a wide screen, sideways
from card to card on a phone, none in between). Above each later section's label sits a small
drawing with a dotted thread that ends on the label's square: a magnifier over a transcript
(AI), a padlock (Privacy), a truck carrying files (Imports), a terminal (MCP and API), a price
tag (Pricing), a speech bubble (Questions) and a paper plane (Get started). They sit in their
sections but outside the content that fades in, so they're already showing before you scroll
to them. They shrink to fit the space above the label, and are left out where they wouldn't fit. Decoration only: hidden from screen readers, no clicks, no animation.

Without JavaScript everything shows at once and the page scrolls normally. With "reduce
motion" on, nothing moves or snaps, and the side lines still show where you are.

## Cache busting

The pages load `style.css`, `pages.css`, `objects.js`, `smooth-scroll.js` and (home page) `home.js` and `connectors.js`, each with a `?v=` version. After changing any of those files, update the version in every HTML page so browsers that saved the old file fetch the new one:

```sh
v=$(cat style.css pages.css objects.js smooth-scroll.js home.js connectors.js | sha256sum | cut -c1-8)
sed -i -E "s/\?v=[0-9a-f]+/?v=$v/g" *.html
```

`_headers` tells browsers to check with Cloudflare before reusing a saved copy.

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

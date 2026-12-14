# Waitlist page

A static page for the hosted Vaundro waitlist: `index.html` and `style.css`,
plus `dovetail-alternative.html` and `vs-condens-aurelius.html` (honest comparisons with
Dovetail, Condens and Aurelius; recheck their facts against each company's own pages before
each launch post, and update the date on each), and the trust pages `security.html`,
`data.html`, `about.html` and `roadmap.html` (styled by `pages.css` on top of `style.css`;
every claim on them comes from `docs/feature-inventory.md` and the code, so update them
together), and `.well-known/security.txt` (renew its `Expires` date within a year),
no build step and no external scripts, fonts or trackers (`objects.js` and the fonts are local files).

Meant to be served at https://vaundro.com from Cloudflare Pages (the domain's DNS is on
Cloudflare). The hosted app itself runs on Railway at https://app.vaundro.com. Not live yet.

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
2. Confirm the hosted plan names and what each one includes (marked as drafts
   in the HTML comment above the plans).
3. Fill in the placeholders in `privacy.html` (draft waitlist privacy notice) and get the
   notice and the consent box under the form reviewed. See `docs/legal/`.
4. Add the demo GIF where the `DEMO GIF` comment is.

Preview locally with `python -m http.server -d site 8080` and open
http://localhost:8080.

## Look and moving objects

The page uses the app's "Blueprint" look (cobalt grid, IBM Plex Mono, Literata).
Fonts are self-hosted in `fonts/` (see `fonts/README.md`). `objects.js` draws the
moving parts: the self-highlighting sample interview in the first screen (`#stage`),
the quote cards visitors can throw (`#quotes`), and the faint drafting tools and grid
points behind the page (`#backdrop`, strength set by `--backdrop` in `style.css`).
Quotes come from `examples/sample-interviews/`. All of it is decorative, hidden from
screen readers, and drawn still when the visitor has "reduce motion" turned on.

## Cache busting

The pages load `style.css`, `pages.css`, `objects.js` and `smooth-scroll.js` with a `?v=` version. After changing any of those files, update the version in every HTML page so browsers that saved the old file fetch the new one:

```sh
v=$(cat style.css pages.css objects.js smooth-scroll.js | sha256sum | cut -c1-8)
sed -i -E "s/\?v=[0-9a-f]+/?v=$v/g" *.html
```

`_headers` tells browsers to check with Cloudflare before reusing a saved copy.

## Search engines

`robots.txt` lets every crawler in and points to `sitemap.xml`. The sitemap lists the
public pages (home, the two comparison pages and the four trust pages); `privacy.html` and `404.html` are `noindex` and left out.
`404.html` is what Cloudflare Pages shows, with a 404 status, for any address that doesn't exist
(without it, unknown addresses showed the home page). It uses root paths (`/style.css`, `/`)
because it can be served at any depth; keep its `?v=` in step with the other pages.
When you add a public page, add it to `sitemap.xml` with a `<link rel="canonical">` in its
`<head>`, and update `<lastmod>` on a page when its content changes.

# Release checklist: v0.1.0

Everything needed to make the first public release, in order. Steps marked
**Maintainer** are for the maintainer alone: anything that makes something
public, changes an account or setting, or posts in the maintainer's name. Steps marked **Claude**
can be prepared by Claude Code on a branch. Since 18 December 2026 a merge to `main`
redeploys the demo, the staging copy and the site (vaundro.com); the hosted app follows the
`live` branch ([releases.md](releases.md)).

Written 14 December 2026, after transcription (#22) was merged; decisions updated the same day.

## Before release day

1. **Claude**: confirm the `tests` workflow is green on `main`, including the
   transcription quality gate. A red `main` blocks the release (and Railway's "Wait for
   CI" keeps it from deploying).
2. **Maintainer**: make sure any open GitHub Support request about old pull request
   pages is closed before the repository goes public. Once it is public, every
   pull request page, commit and past Actions log can be read by anyone.
3. **Claude**: scan the full history and the Actions logs for secrets and personal
   details (email addresses, keys, tokens). A first pass on 14 December 2026 found only
   the made-up test keys in `tests/` and GitHub no-reply addresses as authors; repeat it
   on release day.
4. Decided 14 December 2026 (maintainer, "all as suggested"), done in #23:
   - **Ready-made images**: two per release, the basic one and one with transcription
     built in (`-transcribe` tags), from a matrix in `.github/workflows/docker-image.yml`.
     Neither contains the speech models. The workflow change runs for the first time on
     the release tag, so watch that run (release day, step 3).
   - **Hosted transcription**: yes (maintainer, 14 December). The FAQ answer "Where is my
     data hosted?" in `site/index.html` now says a recording is kept only until its
     transcript is made, then deleted, which is what `app/transcription/jobs.py` does
     (also on failure or cancel). It also says an uploaded transcript file isn't kept, only
     its text and file name: `services.transcript_from_upload` and the Dovetail importer
     read the file in memory and store only what they parse (Starlette spools uploads over
     1 MB to a temporary file that is removed when the request ends). Any future feature
     that keeps original files must change this sentence. The published privacy policy and DPA (`docs/legal/`) list recordings and that rule, and
     say that a database backup can hold a recording that was waiting until the backup is deleted. Before hosted
     opens, the Railway app needs a worker service and `TRANSCRIBE=worker`
     ([transcription.md](transcription.md#railway)).
   - **Dovetail comparison page** (`site/dovetail-alternative.html`): transcription row,
     strengths lists and "Which one fits" updated; English-only accuracy stated.
   - **Waitlist**: removed from the site on 19 Dec 2026; no launch email is sent. Delete the Kit
     list by 6 Feb 2027, as `site/privacy.html` and the privacy policy promise.
5. Done 18 Dec 2026: the lawyer approved the `docs/legal/` texts; they are published on
   vaundro.com and take effect on 7 January 2027.
6. **Maintainer**, decide: the demo blocks uploads, so it can't show transcription.
   Either leave it so, or add a transcript that was made from a recording to
   `examples/demo-workspace/` so visitors see speakers and checked lines.

## Release day

1. **Claude**: on a branch, in `release.toml` set `released = true` and
   `release_date = "YYYY-MM-DD"` (the day's date), run `python scripts/release.py apply`,
   and move anything under "Unreleased" in `CHANGELOG.md` that is going out. That
   switches the CHANGELOG heading, the maturity sentences on `site/about.html` and
   `site/security.html`, and the "Until 0.1.0 is released" line in `SECURITY.md`.
   `pyproject.toml` and `server.json` (the MCP Registry listing) say the version; `python scripts/release.py check` fails if they
   and release.toml differ. **Maintainer** merges.
2. **Maintainer**: make the repository public (Settings, General, Danger Zone, Change
   visibility).
3. **Claude**, on the maintainer's yes: tag the release on `main`.
   ```sh
   git tag -a v0.1.0 -m "Vaundro 0.1.0"
   git push origin v0.1.0
   ```
   The Docker image workflow runs the full tests (10 to 15 minutes with the quality
   gate) and then publishes `ghcr.io/launchtik/vaundro` as `0.1.0`, `0.1` and `latest`
   for amd64 and arm64, and the transcription image as `0.1.0-transcribe`, `0.1-transcribe`
   and `latest-transcribe`. If the tests fail, nothing is published: fix, delete the tag,
   tag again.
4. **Maintainer**: make the image public. A package from a private repository starts
   private: on GitHub, Packages, `vaundro`, Package settings, Change visibility, Public.
   Both images are in the same package. Check they pull without signing in:
   `docker pull ghcr.io/launchtik/vaundro:0.1.0` and `...:0.1.0-transcribe`.
5. **Claude**, then **Maintainer** to merge: switch on the hidden pieces. Everything
   that may only appear once the repository and image are public sits in marked blocks
   (`release:if`), switched from one file, `release.toml`:
   - `repo_public = true`: the GitHub links in the nav and footer of every page in
     `site/`, the "Self-host for free" buttons (homepage hero and both comparison pages),
     the homepage install guide, the final "View on GitHub", the issues paragraphs on
     `about.html` and `roadmap.html`, and the "Get Vaundro" link to
     `site/get.html` in the demo bar (`app/templates/base.html`).
   - `image_public = true`: the "Ready-made image" section of `README.md`, which already
     names the `-transcribe` image for the worker.
   Then `python scripts/release.py apply` and `python scripts/release.py check`.
   `python scripts/release.py list` shows every block and whether it is on.
6. Launch counts (decided 14 December 2026, maintainer: switch them on at release).
   - **Maintainer**: in Cloudflare, Workers & Pages, the Pages project for vaundro.com,
     Metrics, Web Analytics, Enable.
   - **Claude**, on the maintainer's yes, in the demo service's variables on Railway:
     `USAGE_COUNTS=true` and `USAGE_VIEW_PASSWORD` set to a long random value (given to
     the maintainer outside the chat). The demo's start page then says that a few
     actions are counted.
   - **Claude**, then **Maintainer** to merge: `analytics = true` in `release.toml` and
     `python scripts/release.py apply`. This adds the counter script to every site page
     and changes the "Cookies and analytics" section of `site/privacy.html` to describe
     Cloudflare Web Analytics and the counts. Can go in the same merge as step 5.
   - **Claude**: after the deploy, check that `https://demo.vaundro.com/usage` shows the
     day's `home_visit` and `demo_created`. Details: [analytics.md](analytics.md).
7. **Maintainer**: create the Railway template, following
   [railway-template.md](railway-template.md) (build it from scratch, never from the
   live project, whose variables hold real secrets). Then **Claude** sets
   `railway_template = "CODE"` in `release.toml`, runs `apply` (this shows the button
   in `README.md` and on the homepage pricing section), and the **Maintainer** merges.
   Try the button once from a signed-out browser.
8. **Maintainer**: on GitHub, create a release from the `v0.1.0` tag; its notes can be
   the 0.1.0 section of `CHANGELOG.md`. Fill in the repository's About box (description,
   website `https://vaundro.com`, topics).
9. **Claude**: smoke test from the public repository on a clean machine: clone,
   `docker compose up -d --build`, create the first account, upload a transcript,
   highlight, search, export. Then `TRANSCRIBE=worker` with `--profile transcribe` and
   one short recording, once built locally and once with the worker on the
   `0.1-transcribe` image. Check `https://app.vaundro.com/healthz` and the demo after the
   merges have deployed.
10. **Maintainer**: announcement posts. The maintainer writes these himself.

## After the release

- Start a new "Unreleased" section in `CHANGELOG.md`.
- Launch counts: read them at `https://demo.vaundro.com/usage`; what they mean is in
  [analytics.md](analytics.md).
- Before `site/.well-known/security.txt` expires (its `Expires` line, 14 Dec 2027), set a
  new date up to a year ahead.
- Watch the first issues and the Railway template's deploys for setup problems.
- At a new minor version (0.2, 0.3 ...): change both image tags in
  `deploy/railway/template.toml` and in the Railway template itself
  ([railway-template.md](railway-template.md)), and say in `CHANGELOG.md` that Railway
  servers change their image tag ([updating.md](updating.md#on-railway)).
- Recheck the Fireflies and Grain formats against the first real exports people send
  ([recorder-formats.md](recorder-formats.md)).

## Business at checkout (step 81)

Leave `business_checkout = false` until Donghwa says yes. Then: check the Business monthly and
yearly products and launch discounts in Polar production, set `CONTACT_PLANS=` (empty) on the
`vaundro` Railway service, and on a branch set `business_checkout = true`, run
`python scripts/release.py apply` and `check`, and merge. The site switch only shows once
`paid_plans` is also true.

## Paid plans on the website (step 52)

Leave `paid_plans = false` until Donghwa decides to open paid plans. The website publishes
from `main`. This switch does not enable billing or sign-up in the app.

1. Confirm hosted sign-up and the trial work, Starter and Team checkout is ready, and
   hosted MCP and nightly backups are enabled.
2. On a branch set `paid_plans = true` in `release.toml`. Run `python scripts/release.py apply`
   followed by `python scripts/release.py check`.
3. Review the homepage and both comparisons. Check the monthly hours (10, 40, 150),
   the Starter and Team links to https://app.vaundro.com/signup and the Business link to
   hello@vaundro.com. Merge the configuration and generated pages together.

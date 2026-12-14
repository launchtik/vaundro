# Release checklist: v0.1.0

Everything needed to make the first public release, in order. Steps marked
**Maintainer** are for the maintainer (Donghwa) alone: anything that makes something
public, changes an account or setting, or posts in his name. Steps marked **Claude**
can be prepared by Claude Code on a branch; every merge to `main` redeploys the live
app, the demo and the site (vaundro.com), so each merge waits for the maintainer's yes.

Written 14 December 2026, after transcription (#22) was merged.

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
4. **Maintainer**, decide: does hosted Vaundro (app.vaundro.com) offer transcription?
   - If yes: the FAQ answer "Where is my data hosted?" in `site/index.html` says Vaundro
     stores "not audio or video recordings", and the privacy texts (`site/privacy.html`,
     `docs/legal/`) don't mention recordings. Both need a line on recordings being kept
     only until the transcript is made, and the legal drafts go to the lawyer with it.
     The app service also needs a worker (see [transcription.md](transcription.md#railway))
     and the memory it uses.
   - If no: leave `TRANSCRIBE=off` on Railway and keep the FAQ as it is.
5. **Maintainer**, decide: should there be a ready-made image with transcription? The
   image workflow builds without it (`EXTRAS` empty), so `ghcr.io/launchtik/vaundro`
   can't run the worker; Compose builds the worker locally instead. A second tag such as
   `0.1-transcribe` is one more build in `.github/workflows/docker-image.yml`.
6. **Claude**, then **Maintainer** to merge: update the Dovetail comparison page
   (`site/dovetail-alternative.html`), which still describes Vaundro without
   transcription:
   - the "Recording and transcription" row ("Not built. You upload transcript files;
     Vaundro doesn't store audio or video."),
   - "Recordings. Dovetail transcribes for you. Vaundro needs a transcript from your
     recorder or meeting tool.",
   - the "Which one fits" lists ("you already have transcripts from your meeting tool",
     "you want recording and transcription in the same tool").
   Keep it honest: Vaundro transcribes on your own server, optional, off by default,
   English measured, no recording or meeting bot. Bump the `?v=` versions only if
   `style.css` or a script changes (see `site/README.md`).
7. **Maintainer**, decide: the demo blocks uploads, so it can't show transcription.
   Either leave it so, or add a transcript that was made from a recording to
   `examples/demo-workspace/` so visitors see speakers and checked lines.
8. **Maintainer**: the waitlist consent wording in `site/index.html` is marked as a draft
   that needs a lawyer's review before the page goes live, and the privacy officer's
   name in `docs/legal/` is left for the lawyer. Settle whether launch waits for that.

## Release day

1. **Claude**: on a branch, change `## 0.1.0 (not yet released)` in `CHANGELOG.md` to
   `## 0.1.0 (YYYY-MM-DD)` with the day's date, and move anything under "Unreleased"
   that is going out. `pyproject.toml` already says `0.1.0`. **Maintainer** merges.
2. **Maintainer**: make the repository public (Settings, General, Danger Zone, Change
   visibility).
3. **Claude**, on the maintainer's yes: tag the release on `main`.
   ```sh
   git tag -a v0.1.0 -m "Vaundro 0.1.0"
   git push origin v0.1.0
   ```
   The Docker image workflow runs the full tests (10 to 15 minutes with the quality
   gate) and then publishes `ghcr.io/launchtik/vaundro` as `0.1.0`, `0.1` and `latest`
   for amd64 and arm64. If the tests fail, nothing is published: fix, delete the tag,
   tag again.
4. **Maintainer**: make the image public. A package from a private repository starts
   private: on GitHub, Packages, `vaundro`, Package settings, Change visibility, Public.
   Check it pulls without signing in: `docker pull ghcr.io/launchtik/vaundro:0.1.0`.
5. **Claude**, then **Maintainer** to merge: restore the hidden pieces.
   - `README.md`: the "Ready-made image" section (the comment marked `IMAGE`). Say
     there that it doesn't include transcription, unless step 5 above added one.
   - `site/index.html` (three places) and `site/dovetail-alternative.html` (two
     places): the GitHub links in the comments marked `REPO-PUBLIC`.
6. **Maintainer**: create the Railway template, following
   [railway-template.md](railway-template.md) (build it from scratch, never from the
   live project, whose variables hold real secrets). Then **Claude** restores the two
   `RAILWAY-BUTTON` comments in `README.md` with the template's code, and the
   **Maintainer** merges. Try the button once from a signed-out browser.
7. **Maintainer**: on GitHub, create a release from the `v0.1.0` tag; its notes can be
   the 0.1.0 section of `CHANGELOG.md`. Fill in the repository's About box (description,
   website `https://vaundro.com`, topics).
8. **Claude**: smoke test from the public repository on a clean machine: clone,
   `docker compose up -d --build`, create the first account, upload a transcript,
   highlight, search, export. Then `TRANSCRIBE=worker` with `--profile transcribe` and
   one short recording. Check `https://app.vaundro.com/healthz` and the demo after the
   merges have deployed.
9. **Maintainer**: announcement posts. The maintainer writes these himself.

## After the release

- Start a new "Unreleased" section in `CHANGELOG.md`.
- Watch the first issues and the Railway template's deploys for setup problems.
- Recheck the Fireflies and Grain formats against the first real exports people send
  ([recorder-formats.md](recorder-formats.md)).

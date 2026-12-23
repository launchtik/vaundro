# Railway template and "Deploy on Railway" button

For the maintainer. Self-hosters read [installation.md](installation.md#deploy-on-railway).

The template gives self-hosters Vaundro and a Postgres database on their own Railway account in
one click. Its spec is [`deploy/railway/template.toml`](../deploy/railway/template.toml);
`tests/test_railway_template.py` checks that spec against the app's settings and against this
page, so the blocks below are what to paste.

The "Deploy on Railway" buttons (top of `README.md`, the homepage) and the "Deploy on Railway"
section in [installation.md](installation.md#deploy-on-railway) stay hidden until the template
code is in `release.toml` (`railway_template`).

**Current template**: code `vaundro`, named Vaundro, in the maintainer's Railway workspace
(Templates page). Created and test-deployed on 18 December 2026; published to the marketplace
on 23 December 2026 (https://railway.com/deploy/vaundro). Publishing replaced the old code
`ogwF0q`, whose links now 404. To change it, edit that template rather than making a new one,
so the code and the buttons stay the same.

Checked against Railway's docs on 18 December 2026
(https://docs.railway.com/templates/create, https://docs.railway.com/templates/publish-and-share,
https://docs.railway.com/deployments/image-auto-updates).

## What the template contains

Two services.

**Postgres**: Railway's own PostgreSQL database (Add New, Database, PostgreSQL). Leave its
settings as they are; its volume holds all of Vaundro's data. Keep the name `Postgres`: the
variables below refer to it.

**Vaundro**: source **Docker image** `ghcr.io/launchtik/vaundro:1.0`. The image runs the
database migrations, then starts the app on port 8000; leave the start command empty.

Why the image and not the GitHub repository: a template built from the repository deploys
`main`, which has work that isn't released yet, and every deploy waits several minutes for a
Docker build. The image is the tested release, and starts in seconds. The `1.0` tag moves to
each 1.0.x release, so servers that turn on Railway's auto updates get the fixes. At a new minor
release (1.1), change the tag in the spec and in the template (see
[release-checklist.md](release-checklist.md#after-the-release)).

Variables on the Vaundro service (Raw Editor, paste as is):

```
DATABASE_URL=${{Postgres.DATABASE_URL}}
SECRET_KEY=${{secret(64, "abcdef0123456789")}}
SETUP_TOKEN=${{secret(32)}}
BASE_URL=https://${{RAILWAY_PUBLIC_DOMAIN}}
FORWARDED_ALLOW_IPS=*
PORT=8000
ALLOW_SIGNUP=false
TRANSCRIBE=off
```

- `DATABASE_URL`: Railway's URL starts with `postgresql://`; the app switches it to the
  psycopg 3 driver itself (`app/config.py`).
- `SECRET_KEY`, `SETUP_TOKEN`: generated fresh for each person who deploys. `SETUP_TOKEN`
  stops a stranger from claiming a new instance before its owner opens `/setup`.
- `BASE_URL`, `FORWARDED_ALLOW_IPS`: Railway ends HTTPS in front of the app.
- `PORT=8000`: the port Railway sends web traffic to.
- `ALLOW_SIGNUP=false`, `TRANSCRIBE=off`: the defaults, written out so owners find the switch
  in **Variables** when they want to change it.
- Visitor addresses: on Railway the app reads `X-Real-IP` (`CLIENT_IP_HEADER=auto`), which
  Railway's edge sets, so sign-in throttling counts real visitors. Nothing to set.
- Left out on purpose: `AI_API_KEY` (each owner adds their own key later) and email settings
  (Railway's Hobby plan blocks SMTP; owners who want email follow
  [email.md](email.md#hosts-that-block-smtp-railway)).
  Never put a real key, `RAILWAY_AUDIT_TOKEN` or any other secret in the template.

If the composer offers a description field for a variable, these help the person deploying:

| Variable | Description |
|---|---|
| `SETUP_TOKEN` | Paste this on the setup page to create the first account. |
| `SECRET_KEY` | Encrypts saved AI keys. Keep a copy and don't change it later. |
| `ALLOW_SIGNUP` | true lets anyone create an account without an invite. |

Settings on the Vaundro service:

- Networking: **Enable Public Networking**, HTTP, port 8000 (Railway gives it a
  `*.up.railway.app` address).
- Deploy: healthcheck path `/healthz` (it checks the database too).

### Not in the template: the transcription worker

Railway templates can't mark a service as optional, and an idle worker would cost every
deploy money, so the worker is an add-on that owners set up afterwards
([installation.md](installation.md#add-transcription-on-railway)). Its variables:

```
DATABASE_URL=${{Postgres.DATABASE_URL}}
TRANSCRIBE=worker
TRANSCRIBE_MODEL_DIR=/models
```

Image `ghcr.io/launchtik/vaundro:1.0-transcribe`, start command `vaundro transcribe worker`,
a volume at `/models`, no public networking.

## Steps for the maintainer

1. In Railway, open the workspace's **Templates** page (https://railway.com/workspace/templates)
   and click **New Template**. Build it from scratch. Never use "Generate Template from
   Project" on the hosted project: it would copy its variables, which hold real secrets.
2. Add the two services above with their variables and settings, then click
   **Create Template** and copy the template's URL. The code at its end (after `/template/` or
   `/deploy/`) is the template code.
3. Test it: open the template URL in a private window signed in to Railway, deploy it, open
   the app's address, enter `SETUP_TOKEN` from **Variables**, create an account, upload a
   transcript. Then delete the test project so it stops costing money.
4. Put the code in `release.toml` as `railway_template = "CODE"` and run
   `python scripts/release.py apply`. That shows the button at the top of the README and on the
   homepage, and the "Deploy on Railway" section in installation.md.
5. Optional: **Publish** the template to list it in Railway's marketplace. Publishing means
   confirming Railway's terms (that the template is your own work, that you tested it from
   scratch and that you'll maintain it), which is the maintainer's own decision. The button
   works from the template URL without publishing. A draft overview for the listing is below.

Anyone who deploys pays Railway for their own usage; nothing is billed to the maintainer.

### Draft overview for the marketplace listing

> Vaundro is an open-source user research repository. Upload interview transcripts, highlight
> and tag the quotes that matter, search across every interview, and ask AI questions with your
> own API key. Claude can read it through the built-in MCP server.
>
> This template runs the released Vaundro image with a Postgres database. After the deploy, open
> the app's address and paste `SETUP_TOKEN` from the Vaundro service's Variables to create the
> first account. AI is off until you add a key. To transcribe recordings, add the worker
> described at https://github.com/launchtik/vaundro/blob/main/docs/installation.md#add-transcription-on-railway.
>
> License: AGPL-3.0. Source: https://github.com/launchtik/vaundro

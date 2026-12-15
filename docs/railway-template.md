# Railway template and "Deploy on Railway" button

The button in the README and on the homepage is hidden (a block switched by `railway_template`
in `release.toml`) until
two things are true:

1. **The repository is public.** A template that builds from a private GitHub repo
   only works for people who can already read the repo. Everyone else would be asked
   to grant Railway access to a repo they can't see. (A public Docker image on ghcr.io
   would also work; that needs an image workflow first.)
2. **The template exists** in the maintainer's Railway workspace, which gives the
   template code the button links to.

Checked against Railway's docs on 13 December 2026
(https://docs.railway.com/templates/create, https://docs.railway.com/templates/publish-and-share).

## What the template contains

Two services.

**Postgres**: Railway's own PostgreSQL database (Add New, Database, PostgreSQL). Leave
its settings as they are; its volume holds all of Vaundro's data.

**Vaundro**: source GitHub repo `launchtik/vaundro`, branch `main`. Railway builds the
`Dockerfile`, which runs the database migrations and then starts the app on port 8000.

Variables on the Vaundro service (Raw editor, paste as is):

```
DATABASE_URL=${{Postgres.DATABASE_URL}}
SECRET_KEY=${{secret(64, "abcdef0123456789")}}
SETUP_TOKEN=${{secret(32)}}
BASE_URL=https://${{RAILWAY_PUBLIC_DOMAIN}}
FORWARDED_ALLOW_IPS=*
PORT=8000
```

- `DATABASE_URL`: Railway's URL starts with `postgresql://`; the app switches it to the
  psycopg 3 driver itself (`app/config.py`).
- `SECRET_KEY`, `SETUP_TOKEN`: generated fresh for each person who deploys. `SETUP_TOKEN`
  stops a stranger from claiming a new instance before its owner opens `/setup`.
- `BASE_URL`, `FORWARDED_ALLOW_IPS`: Railway ends HTTPS in front of the app (see
  "Running it on a server" in the README).
- Visitor addresses: on Railway the app reads `X-Real-IP` (`CLIENT_IP_HEADER=auto`), which
  Railway's edge sets to the address it sees and replaces if a visitor sends one, so sign-in
  throttling and the demo start limit count real visitors.
- `PORT=8000`: the port Railway sends web traffic to.
- Optional, left out on purpose: `AI_API_KEY` (each owner adds their own key later).
  Never put a real key, `RAILWAY_AUDIT_TOKEN` or any other secret in the template.

Settings on the Vaundro service:

- Networking: **Enable Public Networking**, HTTP, port 8000 (Railway gives it a
  `*.up.railway.app` address).
- Deploy: healthcheck path `/healthz` (it checks the database too).

## Steps for the maintainer

Do these after the repository is public.

1. In Railway, open the workspace's **Templates** page
   (https://railway.com/workspace/templates) and click **New Template**. Build it
   from scratch rather than with "Generate Template from Project": generating from
   the live project would copy its variables, which hold real secrets.
2. Add the two services above with their variables and settings, then click
   **Create Template** and copy the template's URL. The code at its end (after
   `/template/` or `/deploy/`) is the template code.
3. Test it: open the template URL in a private window signed in to Railway, deploy
   it, open the app's address, enter `SETUP_TOKEN` from **Variables**, create an
   account, upload a transcript. Then delete the test project so it stops costing money.
4. Put the code in `release.toml` as `railway_template = "CODE"` and run
   `python scripts/release.py apply`. That shows the button and the "One click on Railway"
   section in the README, and the "Deploy on Railway" button on the homepage.
5. Optional: **Publish** the template to list it in Railway's marketplace. That means
   accepting Railway's publishing terms, which is the maintainer's own decision. The
   button works from the template URL without publishing.

Anyone who deploys pays Railway for their own usage; nothing is billed to the
maintainer.

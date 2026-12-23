# Updating Vaundro

Updates are a backup, a `git pull` and a rebuild. Database changes (migrations) run by
themselves when the app starts, and only move forward.

## With Docker Compose

```sh
cd /path/to/vaundro
docker compose exec -T db pg_dump -U app -Fc app > before-update-$(date +%F).dump
git pull
docker compose up -d --build
docker compose logs api        # check it started without errors
```

If you turned on [transcription](transcription.md), add `--profile transcribe` to the
`up` command so the worker is rebuilt too.

Read [CHANGELOG.md](../CHANGELOG.md) before you update: it says when a release needs anything
from you, such as a new setting.

## On Railway

If you deployed with the Railway template or the steps in
[installation.md](installation.md#deploy-on-railway), your services run the image tag `1.0`
(`1.0-transcribe` for the worker), which moves to every 1.0.x release. Servers set up before
1.0.0 run `0.1`, which stays at 0.1.0: move them to `1.0` as described for a new version below.

- **Fixes in 1.0.x**: on each service, **Settings**, **Source**, **Configure Auto Updates**,
  and pick a maintenance window. Railway then redeploys when a new 1.0 image is published.
- **A new version** (from 0.1 to 1.0, or later 1.0 to 1.1): read [CHANGELOG.md](../CHANGELOG.md)
  first. Make a backup ([backups.md](backups.md#making-a-backup)), then in the Vaundro service's
  **Settings**, **Source**, change the image to the new tag, such as `ghcr.io/launchtik/vaundro:1.0`,
  and deploy. Once it is running, change the worker to the matching `-transcribe` tag, such as
  `1.0-transcribe`. The app updates the database when it starts; a worker on newer code than the
  app could look for tables that aren't there yet, so the app goes first.

## Without Docker

```sh
pg_dump -Fc postgresql://USER:PASSWORD@HOST/DATABASE > before-update.dump
git pull
. .venv/bin/activate
pip install .                  # or ".[transcribe]"
alembic upgrade head
# then restart the app (and the transcription worker) with your process manager
```

## Going back

Migrations can't be undone. To return to an older version, check out that version and
restore the dump you made before updating, into an empty database, as
[backups.md](backups.md#restoring) describes.

## Which versions get fixes

Security fixes go to the newest release only. See [SECURITY.md](../SECURITY.md#supported-versions).

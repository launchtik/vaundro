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

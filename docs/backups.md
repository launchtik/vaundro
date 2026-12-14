# Backups and restoring

When you run Vaundro yourself, backups are your job: Vaundro doesn't make them for you.
Everything lives in the Postgres database (transcripts, highlights, tags, saved AI results,
accounts and logs). Recordings for transcription are only in the database until their
transcript is made, so there are no other files to back up.

You need two things to restore:

1. **A database dump**, made regularly.
2. **Your `.env` file** (or at least its `SECRET_KEY`), kept somewhere safe and separate from
   the dumps. Without the same `SECRET_KEY`, AI keys saved in workspaces can't be read after a
   restore. Everything else still restores; owners would paste their keys again.

## Making a backup

With Docker Compose:

```sh
docker compose exec -T db pg_dump -U app -Fc app > vaundro-$(date +%F).dump
```

To run it every night at 03:00, add a line like this to the server's crontab
(`crontab -e`):

```
0 3 * * * cd /path/to/vaundro && docker compose exec -T db pg_dump -U app -Fc app > backups/vaundro-$(date +\%F).dump
```

A dump holds your interview transcripts. Store it encrypted, off the server (another
machine or object storage), and delete old ones on a schedule you choose. Try a restore once
so you know it works.

Without Docker, use `pg_dump -Fc` against your own database the same way. A managed
Postgres service may already take snapshots; check how long it keeps them.

## Restoring

Restore into an empty database, with the same or a newer Vaundro version:

```sh
# On a new machine: clone the repository and put your saved .env back first.
# On the same machine: `docker compose down -v` first. This DELETES the current database.
docker compose up -d --wait db
docker compose exec -T db pg_restore -U app -d app --no-owner < vaundro-2027-01-12.dump
docker compose up -d --build
```

The app applies any newer database migrations when it starts.

## Workspace export is not a backup

Owners can download one workspace as a zip (**Settings, export and delete**). It has
transcripts as text and JSON, highlights and tags as CSV and JSON, saved AI results, and
members and roles, but never AI keys. It's a copy for people to read or move elsewhere.
Vaundro can't import it back yet; that is [planned](https://vaundro.com/roadmap).

## Railway

Check whether your Railway plan backs up the database. If it doesn't, make dumps yourself
with `pg_dump` against the database's address from another machine.

Railway keeps its own audit log (who opened the server or database from its dashboard,
deploys, variable changes) for 48 hours on Trial and Hobby and 30 days on Pro. To keep it
longer, set `RAILWAY_AUDIT_TOKEN` to a Railway workspace token: Vaundro then copies the
entries every 6 hours into an append-only table that it keeps for at least a year. Check that
it works with `vaundro railway-audit status` or `GET /healthz/railway-audit`. Nothing alerts
you when a copy fails, so look now and then.

## The hosted service

On the planned hosted service, nightly backups are part of the plans. See
[the security page](https://vaundro.com/security#backups) for what's decided so far.

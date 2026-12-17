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

## Nightly encrypted copy to R2 or S3

Vaundro can make the nightly copy itself and keep it off the server. Once a day, at
`BACKUP_HOUR_UTC`, it runs `pg_dump -Fc`, encrypts the dump with [age](https://age-encryption.org)
to a public key you give it, and uploads the result to an S3-compatible bucket such as
Cloudflare R2. The unencrypted dump is never written to disk, and the server only ever holds
the public key, so someone who gets into the server or the bucket can't read the copies.

The Docker image includes `pg_dump` and `age`. Without Docker, install `postgresql-client`
(the same major version as your database or newer) and `age`.

1. **Make a key pair on your own computer, not the server:** `age-keygen -o vaundro-backup-key.txt`.
   It prints the public key (`age1...`). Keep the file safe and off the server, for example in
   your password manager. Without it the copies can't be opened.
2. **Make a bucket.** On Cloudflare: R2, Create bucket. Add a lifecycle rule that deletes
   objects after the number of days you want to keep (for example 30).
3. **Make an access key for that bucket only**, with object read and write (R2: Manage API
   tokens, Object Read & Write, this bucket). Vaundro never deletes copies, so the key needs no
   more; the lifecycle rule does the deleting.
4. **Set** `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY_ID`,
   `BACKUP_S3_SECRET_ACCESS_KEY` and `BACKUP_AGE_RECIPIENT` (the `age1...` key), and restart.
5. **Check it:** `vaundro backup run` makes a copy now. `vaundro backup status` or
   `GET /healthz/backup` shows the last success; `stale` turns `true` after 26 hours without one.

If the server was down at the nightly hour, it makes a copy about 15 minutes after it starts
again when the last one is older than 20 hours. Two servers on one database never copy at once.

### Restoring from a nightly copy

On your own computer, with the private key:

```sh
vaundro backup list                       # or list the bucket in Cloudflare's dashboard
vaundro backup fetch vaundro-2027-01-12T180000Z.dump.age
age -d -i vaundro-backup-key.txt vaundro-2027-01-12T180000Z.dump.age > vaundro.dump
```

Then restore `vaundro.dump` as below. Try this once after setting it up, into a scratch
database, so you know the key and the copies work.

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

Check whether your Railway plan backs up the database. If it doesn't, turn on the
[nightly encrypted copy](#nightly-encrypted-copy-to-r2-or-s3), or make dumps yourself with
`pg_dump` against the database's address from another machine.

Railway keeps its own audit log (who opened the server or database from its dashboard,
deploys, variable changes) for 48 hours on Trial and Hobby and 30 days on Pro. To keep it
longer, set `RAILWAY_AUDIT_TOKEN` to a Railway workspace token: Vaundro then copies the
entries every 6 hours into an append-only table that it keeps for at least a year. Check that
it works with `vaundro railway-audit status` or `GET /healthz/railway-audit`. Nothing alerts
you when a copy fails, so look now and then.

## The hosted service

On the planned hosted service, nightly backups are part of the plans. See
[the security page](https://vaundro.com/security#backups) for what's decided so far.

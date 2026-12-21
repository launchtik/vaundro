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

The Docker image includes `age` and the PostgreSQL 18 `pg_dump`, which can copy PostgreSQL 18 and
any older server (`pg_dump` refuses a server newer than itself). Without Docker, install
`postgresql-client` (the same major version as your database or newer) and `age`.

1. **Make a key pair on your own computer, not the server:** `age-keygen -pq=false -o vaundro-backup-key.txt`.
   It prints the public key (`age1...`, 62 characters). age 1.4 and newer make a much longer
   post-quantum key (`age1pq1...`) unless you add `-pq=false`; Vaundro needs the classic kind. Keep the file safe and off the server, for example in
   your password manager. Without it the copies can't be opened.
2. **Make a bucket.** On Cloudflare: R2, Create bucket. Add a lifecycle rule that deletes
   objects after the number of days you want to keep (for example 30). If it isn't 30, set
   `BACKUP_KEEP_DAYS` to the same number: the delete buttons tell people when deleted data is
   gone from the backups too.
3. **Make an access key for that bucket only**, with object read and write (R2: Manage API
   tokens, Object Read & Write, this bucket). Vaundro never deletes copies, so the key needs no
   more; the lifecycle rule does the deleting.
4. **Set** `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY_ID`,
   `BACKUP_S3_SECRET_ACCESS_KEY` and `BACKUP_AGE_RECIPIENT` (the `age1...` key), and restart.
5. **Check it:** `vaundro backup run` makes a copy now. `vaundro backup status` or
   `GET /healthz/backup` shows the last success; `stale` turns `true` after 26 hours without one.
6. **Do a [restore drill](#restore-drill)** with the private key, so you know the key and the
   copies work.

If the server was down at the nightly hour, it makes a copy about 15 minutes after it starts
again when no copy has succeeded since that hour. The nightly copy always runs, even if a
catch-up copy ran earlier that day. Two servers on one database never copy at once.

### What each nightly run checks

Next to each copy, Vaundro uploads `<same name>.manifest.json.age`, encrypted to the same key: the
size and SHA-256 of the copy, the database version, and every table's row count and a checksum of its
contents, all taken from the same database snapshot as the dump. It holds no interview text. After
uploading, Vaundro downloads the copy again and compares its SHA-256; a copy that didn't arrive whole
counts as a failed run.

With [email alerts](alerts.md) on, you hear about it when:

- backups are set up but can't run (for example `pg_dump` or `age` missing from the image),
- no copy has succeeded for over a day (the last error is in the email),
- the newest copy is less than half the size of the one before (once copies are over 64 KB), which is
  worth a restore drill unless a lot of data was deleted on purpose.

The server can't open its own copies, so it can't prove they restore. Only a restore drill with the
private key does that.

### Restore drill

Do this once after setting backups up, then about once a month, on your own computer. It restores a
copy into a new, empty scratch database and checks every table against the manifest.

1. **Install the tools** (once). On a Mac with [Homebrew](https://brew.sh):

   ```sh
   brew install age postgresql@18
   brew services start postgresql@18
   export PATH="$(brew --prefix postgresql@18)/bin:$PATH"
   ```

   On a Mac without Homebrew: install [Postgres.app](https://postgresapp.com) (its tools are in
   `/Applications/Postgres.app/Contents/Versions/latest/bin`; add that folder to `PATH`), and download
   `age` from its [releases page](https://github.com/FiloSottile/age/releases) and unpack it into a
   folder such as `~/age`.

   On Debian or Ubuntu: `sudo apt install age postgresql`. The PostgreSQL tools must be the same major
   version as the server that made the copy, or newer. Python 3.9 or newer is enough; you don't need to
   install Vaundro or its packages.
2. **Get the restore script:** `git clone https://github.com/launchtik/vaundro && cd vaundro`
   (or `git pull` in an existing clone).
3. **Make a scratch database:** `createdb vaundro_drill`.
4. **Get the copy.** Either download the newest `.dump.age` file and its `.manifest.json.age` file
   from the bucket in Cloudflare's dashboard (R2, your bucket, Objects) into one folder, or let the
   script download them: set `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY_ID` and
   `BACKUP_S3_SECRET_ACCESS_KEY` in your shell (an R2 token with Object Read on this bucket is enough;
   add `BACKUP_PREFIX` if you use one).
5. **Restore and check:**

   ```sh
   # files you downloaded (the manifest is found next to the copy):
   python3 -m app.restore --file ~/Downloads/vaundro-2027-01-12T180000Z.dump.age \
       --identity vaundro-backup-key.txt --into postgresql://localhost/vaundro_drill
   # or straight from the bucket:
   python3 -m app.restore --latest --identity vaundro-backup-key.txt --into postgresql://localhost/vaundro_drill
   ```

   The drill database needs pgvector, as the copy includes it (Postgres.app and Homebrew's
   `pgvector` package have it). It checks the copy against its manifest, refuses any database that isn't empty, decrypts the copy
   straight into `pg_restore` (the plain dump never touches your disk), then compares every table.
   It ends with `Every table matches the copy's manifest.` and exits 0, or lists each table that
   differs and exits 1.
6. **Clean up:** `dropdb vaundro_drill`, and put the key file back where you keep it.
7. **Record it.** On the [operator dashboard](admin-dashboard.md), press **Record a drill today** (or run
   `vaundro backup drill-done COPY` on the server). The dashboard warns when the last one is over 35 days old.

`python3 -m app.restore --list` lists the copies in the bucket. On a server with Vaundro installed,
`vaundro backup restore ...` is the same command, and `vaundro backup fetch KEY` downloads a copy with
its manifest.

### Restoring the service from a nightly copy

When the live database is lost or damaged:

1. **Stop writes:** take the app and the transcription worker down (on Railway: remove their active
   deployments), so nothing writes to a half-restored database.
2. **Make a new, empty database.** On Railway: add a new PostgreSQL service in the same project. Don't
   restore into the damaged one; keep it until the new one is checked.
3. **Restore into it from your computer** with the drill's command, `--into` set to the new
   database's public address (on Railway: the new database's Variables tab, `DATABASE_PUBLIC_URL`).
   Pick the newest copy from before the damage with `--key` (see `--list`). Wait for
   `Every table matches the copy's manifest.`
4. **Point the app at it:** set the app's and the worker's `DATABASE_URL` to the new database (on
   Railway, a reference to the new service's `DATABASE_URL`) and deploy. The app applies any newer
   migrations as it starts. Keep the same `SECRET_KEY`, or saved AI keys can't be read.
5. **Check:** sign in, open a few projects and search. `vaundro backup run` makes a fresh copy of the
   restored database; `GET /healthz/backup` should show it.
6. **Afterwards:** anything written after the copy you restored is gone. Tell the people affected.
   Delete the old database only once you're sure.

## Restoring

Restore into an empty database, with the same or a newer Vaundro version. Where search by meaning was set
up, the copy includes the pgvector extension, so the database you restore into needs pgvector too
(Railway's Postgres and the `pgvector/pgvector` image in `docker-compose.yml` have it;
[search-by-meaning.md](search-by-meaning.md)):

```sh
# On a new machine: clone the repository and put your saved .env back first.
# On the same machine: `docker compose down -v` first. This DELETES the current database.
docker compose up -d --wait db
docker compose exec -T db pg_restore -U app -d app --no-owner < vaundro-2027-01-12.dump
docker compose up -d --build
```

The app applies any newer database migrations when it starts.

## The recycle bin is not a backup either

Deleted projects, interviews, highlights, tags, reports and decision notes stay in
the workspace's recycle bin for `BIN_DAYS` (30 by default) and can be restored from
there ([recycle-bin.md](recycle-bin.md)). The bin lives in the same database, so it
doesn't protect against losing the database. It is in backups like everything else:
a restored backup brings back the bin as it was that night. Deleting something for
good from the bin doesn't remove it from backups made before; those expire on their
own schedule.

## Workspace export is not a backup

Owners can download one workspace as a zip (**Settings, export and delete**) and import it
into an empty workspace on another Vaundro ([export-import.md](export-import.md)). It moves
one workspace's research, but leaves out accounts, passwords, keys and logs, so it can't
bring back a whole server. Use the backups above for that.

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

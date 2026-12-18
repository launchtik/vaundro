# Installing Vaundro

Vaundro is one web app and a Postgres database. The easiest way to run both is Docker
Compose, on your laptop to try it or on a small server for your team.

- [What you need](#what-you-need)
- [Install with Docker Compose](#install-with-docker-compose)
- [Create the first account](#create-the-first-account)
- [Put it on a server with HTTPS](#put-it-on-a-server-with-https)
- [Install without Docker](#install-without-docker)
- [After installing](#after-installing)

## What you need

- **Docker** with **Compose 2.24 or newer** (`docker compose version`). Docker Desktop on
  Mac and Windows includes both.
- A small server is enough: the app and database use about 150 MB of memory when idle, so
  1 GB leaves room for a team. Turning on [transcription](transcription.md) needs about 3 GB
  more while a recording is being transcribed and about 1 GB of disk for the speech models.
  On a 2-vCPU, 4 GB machine an hour of audio takes about 28 minutes.
- `git` and `openssl` (both come with macOS and most Linux systems).

Nothing else: no account with us and no licence key. Vaundro has no telemetry or update checks.

## Install with Docker Compose

```sh
git clone https://github.com/launchtik/vaundro.git
cd vaundro
echo "SECRET_KEY=$(openssl rand -hex 32)" > .env
docker compose up -d --build
```

The first build takes a few minutes. When it's done, open <http://localhost:8000>.

`SECRET_KEY` encrypts the AI keys that workspaces save. **Keep a copy of `.env`** with your
backups: with a different `SECRET_KEY`, saved AI keys can't be read and owners must paste
them again. Every other setting goes in the same `.env` file; they are all listed in
[configuration.md](configuration.md). After changing `.env`, run `docker compose up -d` again.

To check that it's running:

```sh
docker compose ps                 # db and api should be "running" (db also "healthy")
docker compose logs api           # the last lines should say "Application startup complete"
curl http://localhost:8000/healthz    # {"status":"ok"} once the database answers
```

The database lives in a Docker volume (`pgdata`), so it survives restarts and rebuilds.
`docker compose down` keeps it; `docker compose down -v` **deletes it**.

## Create the first account

The first visit opens `/setup`, where you create the first account. You become the owner of
your first workspace.

If the server can be reached by other people before you get there (it's on the internet, or
on a shared network), set a setup token first, so nobody else can claim it:

```sh
echo "SETUP_TOKEN=$(openssl rand -hex 16)" >> .env
docker compose up -d
grep SETUP_TOKEN .env             # paste this value on the setup page
```

After that, people join by invite only: an owner invites them from the workspace's
**Members** page and sends them the link (Vaundro doesn't email invites). Roles and the other
account settings are on the [security page](https://vaundro.com/security) and in
[configuration.md](configuration.md#accounts-and-sign-in).

To look around with sample data first, load six made-up interviews into a "Demo team"
workspace that your account owns:

```sh
docker compose exec api python -m app.demo
```

## Put it on a server with HTTPS

Vaundro speaks plain HTTP on port 8000. Before you open it to the internet, put a reverse
proxy that handles HTTPS in front of it and keep port 8000 closed.

With [Caddy](https://caddyserver.com) on the same machine (it gets the certificate for you):

1. Point your domain's DNS at the server and open ports 80 and 443.
2. Install Caddy and put this in `/etc/caddy/Caddyfile`, then reload Caddy:

   ```
   research.example.com {
       reverse_proxy 127.0.0.1:8000
   }
   ```

3. Add these lines to `.env` and run `docker compose up -d` again:

   ```sh
   BIND_ADDRESS=127.0.0.1                  # publish port 8000 on this machine only
   BASE_URL=https://research.example.com   # invite links, Secure cookies, same-site check
   FORWARDED_ALLOW_IPS=*                   # trust Caddy's X-Forwarded-* headers (only this machine can reach the app now)
   ```

nginx, Traefik or a cloud load balancer work the same way, as long as they pass
`X-Forwarded-Proto` and `X-Forwarded-For`. Postgres isn't published on any host port; only
the app's containers can reach it.

**Railway and similar hosts** end HTTPS for you. Set `BASE_URL` to the https address and
`FORWARDED_ALLOW_IPS=*`. Railway setup, including the transcription worker, is in
[transcription.md](transcription.md#railway); the audit log copy is in
[backups.md](backups.md#railway).

## Install without Docker

You need Python 3.12 and Postgres 15 or newer.

```sh
git clone https://github.com/launchtik/vaundro.git
cd vaundro
python3.12 -m venv .venv && . .venv/bin/activate
pip install .                              # or ".[transcribe]" for transcription
cp .env.example .env                       # then edit DATABASE_URL and SECRET_KEY
alembic upgrade head                       # creates the tables
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Run it under a process manager (systemd, supervisord) so it restarts after a reboot, and put
it behind HTTPS as above. Run `alembic upgrade head` again after every update.

## After installing

- [ ] `.env` is copied somewhere safe, apart from the server.
- [ ] Backups run every night, and you have restored one once: [backups.md](backups.md).
- [ ] Someone hears when it's down: [alerts.md](alerts.md).
- [ ] On the internet: HTTPS in front, port 8000 closed, `BASE_URL` set.
- [ ] AI, if you want it: a key from [Anthropic, OpenAI or Azure](ai-providers.md), or a
      [model on your own machine](local-ai.md). Without AI, everything else works.
- [ ] Transcription, if you want it: [transcription.md](transcription.md).
- [ ] Moving from Dovetail or a call recorder: [imports.md](imports.md).
- [ ] You know how to update: [updating.md](updating.md).

## Running it for a team

What the hosted service does for itself, and what each piece needs on your own server.

**Backups.** `pg_dump` by hand works ([backups.md](backups.md#making-a-backup)). For a team,
set the `BACKUP_*` settings: every night the server dumps the database, encrypts it with an
[age](https://age-encryption.org) key whose private half stays off the server, and uploads it to
Cloudflare R2 or any S3 bucket. `/healthz/backup` answers `stale` when the last copy is more
than a day old. A backup you have never restored is a guess, so do the
[restore drill](backups.md#restore-drill) once after setting it up and then about once a month.
It restores the newest copy into a scratch database and checks it, without touching the live
one.

**Alerts.** With email set up, `ALERT_EMAIL` gets an email when the site stops answering,
errors pile up, a backup stops, recordings wait with no worker, or email starts bouncing
([alerts.md](alerts.md)). Send yourself a test with `vaundro alerts test`. Add an outside
uptime monitor on `/healthz` as well, since a server that is down can't email you.

**Error reports.** Off by default. Set `SENTRY_DSN` to send app and worker errors to
[Sentry](https://sentry.io), with names, email addresses, interview text and request bodies
taken out first ([error-reports.md](error-reports.md)).

**Transcription.** Run it as its own worker (`TRANSCRIBE=worker`) so a long recording never
slows the web app. Measured in December 2026 on a Railway worker with 4 GB of memory and 2
vCPUs, the default `whisper-turbo` model, `TRANSCRIBE_THREADS=2`: a 1-hour recording took about
28 minutes and peaked at about 2.75 GB. A 2 GB machine is too small for `whisper-turbo`; use
`parakeet-v3` (about 1.6 GB, 25 European languages) or a bigger machine. More threads finish
sooner on a dedicated machine but use more CPU time in total
([transcription.md](transcription.md#speech-models)).

**Updates.** Every merge to `main` has passed the full test suite; releases are tagged
(`v0.1.0`) and published as Docker images. Read the changelog first, back up, and update as
[updating.md](updating.md) describes. Migrations run when the app starts.

Something not working? See [troubleshooting.md](troubleshooting.md).

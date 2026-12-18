# Troubleshooting

Find the message you see, or the symptom. Commands assume Docker Compose; run them in the
folder with `docker-compose.yml`.

First, two commands that answer most questions:

```sh
docker compose ps              # is everything running?
docker compose logs --tail 100 api
```

## Installing and starting

**`docker compose up` fails with an error about `env_file`.**
Your Docker Compose is older than 2.24 (`docker compose version`). Update Docker or Docker
Desktop.

**The page doesn't open at `http://localhost:8000`.**
Check that `api` is running and its log ends with "Application startup complete". If the
log shows a database error, wait for `db` to become healthy and run `docker compose up -d`
again. If you set `BIND_ADDRESS=127.0.0.1`, the app is only reachable from the server
itself or through your proxy.

**A setting in `.env` seems to have no effect.**
Run `docker compose up -d` after changing `.env` (a restart isn't enough; the container has
to be recreated). `docker compose config` shows what each container gets.

**The setup page asks for a setup token you don't know.**
`SETUP_TOKEN` is set in `.env` (or your host's variables). Copy it from there.

**I lost the owner's password.**
With [email](email.md) set up, use "Forgot your password?" on the log-in page. Otherwise, on the
server: `docker compose exec api vaundro reset-password you@example.com`.

## Signing in

**I lost the phone with my authenticator app.**
Type one of your recovery codes where the log-in page asks for the code. If you have none left, whoever
runs the server turns two-factor sign-in off for you: `docker compose exec api vaundro reset-2fa you@example.com`.
Then log in with your password and turn it on again on the Account page.

**A workspace sends me to the Account page instead of opening.**
Its owners require two-factor sign-in. Turn it on under Account, Two-factor sign-in, and the workspace opens again.
API tokens and MCP see the workspace again at the same moment. Nothing in the workspace was deleted.

**"Only takes people with an email address at ..." when I accept an invite.**
The workspace's owners limit who can join to some email domains. Log in with an address at one of them, or ask an
owner. The domain must match exactly: `example.com` doesn't cover `mail.example.com`.

**"That code isn't right" although the app shows it.**
Codes depend on the time. Set your phone's clock to update automatically, and check the server's clock too.

**"Too many failed attempts. Wait 15 minutes and try again."**
Ten wrong passwords in 15 minutes for one email, or from one IP address. Wrong passwords on the account page
(changing the password, two-factor, deleting the account) count too, and show "Too many wrong passwords". Wait, or
restart the
app, which clears the counter. Behind a proxy without `FORWARDED_ALLOW_IPS`, everyone looks
like the same IP address, so one person's mistakes can lock out others: set it as in
[installation.md](installation.md#put-it-on-a-server-with-https).

**"Cross-site request refused: the Origin of this request is not this site."**
Vaundro is behind a proxy and doesn't know its public address. Set `BASE_URL` to the address
people use, such as `https://research.example.com`.

**"You were signed out because your session expired or was idle too long."**
Sign-ins end after 2 hours without activity and after 30 days at most. Change this with
`SESSION_IDLE_MINUTES` and `SESSION_DAYS` ([configuration.md](configuration.md#accounts-and-sign-in)).

**Invite links point at the wrong address (such as `http://localhost:8000`).**
Set `BASE_URL`.

**The activity log shows the proxy's IP address for everyone.**
Set `FORWARDED_ALLOW_IPS` to the proxy's address, or `*` if only the proxy can reach the app.

## AI

**"AI is not set up."**
Add a key in the workspace's **AI settings** (owners), or set `AI_API_KEY` on the server.
See [ai-providers.md](ai-providers.md).

**"Set SECRET_KEY on the server before saving an API key in a workspace."**
Add `SECRET_KEY` to `.env` ([installation.md](installation.md#install-with-docker-compose))
and run `docker compose up -d`.

**"The saved API key cannot be read (SECRET_KEY changed?). Enter the key again."**
`SECRET_KEY` is different from when the key was saved, often after a restore without the
old `.env`. Put the old `SECRET_KEY` back, or paste the key again.

**"Could not reach the AI server at …"**
The base URL is wrong, or the model server isn't running or can't be reached from Vaundro.
Inside Docker, `localhost` is the container: use `http://host.docker.internal:11434/v1` for
Ollama on the same machine. See [local-ai.md](local-ai.md).

**"The AI server at … took too long to answer."**
Local models on a CPU can be slow. Raise `AI_TIMEOUT_SECONDS`, use a smaller model, or ask
about fewer interviews.

**"The model … answered in the wrong format", or many quotes marked as not found.**
The model is too small to follow Vaundro's answer format reliably. Try again, or use a larger
model ([local-ai.md](local-ai.md#which-model)).

**"… is too long to analyse in one request"**
The project's text is above `AI_MAX_INPUT_CHARS`. Narrow the request (fewer highlights or a
shorter interview), or raise the limit if your model's context window allows it.

**Answers ignore most of the interviews with a local model.**
The model's context window is smaller than what Vaundro sends. Raise the model's context
(`OLLAMA_CONTEXT_LENGTH`) and lower `AI_MAX_INPUT_CHARS` to match
([local-ai.md](local-ai.md#which-model)).

## Transcription

**There's no "Transcribe a recording" box.**
`TRANSCRIBE` is `off`. Set `TRANSCRIBE=worker` and start with
`docker compose --profile transcribe up -d --build` ([transcription.md](transcription.md)).

**"Nothing is transcribing on this server right now, so the recording will wait until the
transcription worker starts."**
The worker isn't running. Start it with `--profile transcribe`, and check
`docker compose logs worker`.

**A recording waits a long time at first.**
The first one downloads the speech models (about 1 GB). Fetch them in advance with
`docker compose --profile transcribe run --rm worker vaundro transcribe download`.

**The worker stops, or the server runs out of memory.**
Transcription needs about 2.5 GB with `whisper-turbo` and more for long recordings. Use
`parakeet-v3` (English and European languages), shorter recordings, or a bigger server.

**"The recording is … long; the limit on this server is …"**, or the file is refused as too
big.
Upload just the audio where you can: an .m4a or .mp3 of an hour is usually 30 to 60 MB, while
the video of the same call can be several hundred. On your own server, raise
`TRANSCRIBE_MAX_MINUTES` or `TRANSCRIBE_MAX_UPLOAD_MB`, with the memory note above in mind. Behind
Cloudflare, keep the upload limit at 100 MB or less, because Cloudflare refuses larger requests.

**"This file has no sound track."**, **"No speech was found in this recording."**
Check that the file plays and has sound. A video with a separate audio file needs the audio
file.

## Imports

**An upload is refused.**
Transcript files must be `.vtt`, `.srt`, `.docx`, `.txt`, `.md`, `.json` or `.csv`, up to
5 MB each.

**"CSV is not UTF-8; export it again as UTF-8"**
Open the CSV in a spreadsheet app and save it as "CSV UTF-8".

**The Dovetail import finds no highlight text.**
Type the column names from your file into the mapping fields on the preview page
([imports.md](imports.md#from-dovetail)).

## Plans (hosted service)

**A workspace can be read but nothing can be changed.**
Its trial or plan ended, or it has more editors than its plan allows. Nothing was deleted. An
owner picks a plan on Billing, or chooses who stays an editor (Billing, Choose who stays
active). [hosted-guide.md](hosted-guide.md#when-a-plan-ends-or-gets-smaller) lists each case.

**A control has a "Team plan" note and doesn't work.**
That feature is on Team and Business only ([hosted-guide.md](hosted-guide.md#plans-and-limits)).

**A recording waits with a note about transcription hours.**
It is longer than the transcription hours left this month. It waits and is transcribed by itself
once there is time (a new month, or a bigger plan), or an editor removes it.

**The file is refused as too big on app.vaundro.com.**
The hosted limit is 100 MB a file. Upload just the audio (`.m4a` or `.mp3`).

**"too many requests: this account's plan allows … API and MCP requests a minute"**
Wait the number of seconds it gives. The limit is per token's account, set by the highest plan
among its workspaces.

## Backups and alerts

**`/healthz/backup` says `stale`.**
No copy has succeeded for over a day. `docker compose logs api | grep -i backup` shows why.
Common causes: a `BACKUP_*` setting is missing or wrong (the log says which), the bucket token
can't write, or `pg_dump` is older than the database server ("server version mismatch"; the
image installs the PostgreSQL 18 tools, so rebuild it after updating).

**"BACKUP_AGE_RECIPIENT must be an age public key"**
The key is a post-quantum one (it starts with `age1pq1`), which newer `age-keygen` makes by
default. Make a classic key with `age-keygen -pq=false -o backup.key` and set the `age1...` line
it prints ([backups.md](backups.md#nightly-encrypted-copy-to-r2-or-s3)).

**No alert emails arrive.**
`vaundro alerts test` sends one. If it fails, email isn't set up ([email.md](email.md)); if it
says sent but nothing arrives, look in spam and in your mail service's log.

## MCP

**Claude can't connect, or finds nothing.**
See the table in [mcp.md](mcp.md#when-it-doesnt-work).

## Still stuck?

On the hosted service, open a request at https://app.vaundro.com/support. The help page,
`/help` on any Vaundro server, explains the AI and transcription errors.

When you run your own server, write to hello@vaundro.com with what you did, what you expected
and what you saw, plus the last lines of `docker compose logs api` with anything private
removed, or [open an issue on GitHub](https://github.com/launchtik/vaundro/issues). Security
problems go to security@vaundro.com, as [SECURITY.md](../SECURITY.md) describes.

# Alerts by email

Vaundro can email you when something on the server breaks, so you hear about it before the
people using it do. It sends an email when:

- **the site stops answering** (with `ALERT_WATCH_URL`, see below),
- **server errors pile up**: `ALERT_ERROR_THRESHOLD` or more in one check,
- **the nightly database copy** hasn't succeeded for over a day, is set up but can't run, or the
  newest copy is less than half the size of the one before ([backups.md](backups.md#what-each-nightly-run-checks)),
- **copying Railway's audit log** has stopped ([backups.md](backups.md#railway)),
- **recordings wait** more than 15 minutes with no transcription worker running
  ([transcription.md](transcription.md)).

A problem sends one email, the same email again every `ALERT_REPEAT_HOURS` while it lasts,
and a short "Resolved" email when it's fixed. Two containers, or a restart, don't send it
twice. Alerts never include interview content, names or email addresses: only what failed,
where (a route such as `/p/{slug}`, never the full address) and how often.

## Turning it on

1. Set up [email](email.md) first: alerts use the same settings. `BASE_URL` isn't
   needed for alerts.
2. Set `ALERT_EMAIL` to the address that should get them, and restart.
3. Send a test: `vaundro alerts test`. `vaundro alerts check` runs the checks once and
   prints what it finds.

## Watching that the site is up

A server can't email you that it's down. Run the check from somewhere else and point
`ALERT_WATCH_URL` at the web app's `/healthz` (it answers `{"status": "ok"}` when the app and
its database work):

- **On Railway with a transcription worker:** set `ALERT_EMAIL` and the email settings on
  the worker service too, and `ALERT_WATCH_URL=https://your-app.example.com/healthz` there.
  The worker then watches the web app, and the web app runs the other checks.
- **From outside your host:** this is the only way to hear about the host itself going down.
  A free uptime monitor (UptimeRobot, Better Stack, Cloudflare health checks and others) can
  check `/healthz` every few minutes and email you. Use one as well as the above.

The site counts as down after two failed checks in a row, 15 seconds each.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `ALERT_EMAIL` | none | Where alerts go. Turns alerts on once email is set up |
| `ALERT_WATCH_URL` | none | An address to check every time, usually another service's `/healthz` |
| `ALERT_CHECK_MINUTES` | `5` | How often to check |
| `ALERT_REPEAT_HOURS` | `12` | How often to repeat an alert while the problem lasts |
| `ALERT_ERROR_THRESHOLD` | `5` | Server errors in one check before an alert |

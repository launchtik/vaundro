# Alerts by email

Vaundro can email you when something on the server breaks, so you hear about it before the
people using it do. It sends an email when:

- **the site stops answering** (with `ALERT_WATCH_URL`, see below),
- **server errors pile up**: `ALERT_ERROR_THRESHOLD` or more in one check,
- **the nightly database copy** hasn't succeeded for over a day, is set up but can't run, or the
  newest copy is less than half the size of the one before ([backups.md](backups.md#what-each-nightly-run-checks)),
- **copying Railway's audit log** has stopped ([backups.md](backups.md#railway)),
- **recordings wait** more than 15 minutes with no transcription worker running
  ([transcription.md](transcription.md)), or more than an hour while a worker runs,
- **a recording fails because of the server** even after it was tried again (see below),
- **email fails**: sends that don't go out, or bounces and spam reports above the rates at which
  Resend starts limiting an account,
- **a day costs far more than usual**: transcription hours or emails sent.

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
| `ALERT_EMAIL_FAILURES` | `3` | Emails that couldn't be sent in about an hour before an alert |
| `ALERT_SPIKE_FACTOR` | `3` | A day with this many times the usual daily transcription or email counts as a spike |
| `ALERT_SPIKE_MIN_HOURS` | `3` | ...and only with at least this many hours transcribed that day |
| `ALERT_SPIKE_MIN_EMAILS` | `60` | ...or at least this many emails sent that day |
| `ALERT_SUPPORT_HOURS` | `4` | Email the operators this long before a support reply is due (0 = off) |

## Automatic responses

Some problems are handled before anyone is emailed:

- **A recording that stops or crashes is tried again.** If a transcription stops reporting progress for
  10 minutes (the worker restarted or ran out of memory) or fails with an error that isn't about the
  file, it goes back in the queue with the recording it already has. Nobody has to upload it again. If
  the second try fails too, the recording is marked failed, the person who uploaded it sees why, and
  you get one alert: "N recording(s) failed to transcribe after a retry". An error about the file itself
  (no sound track, no speech) isn't retried and isn't an alert: it's the uploader's to fix. /ops shows
  how many were retried and how many failed because of the server in the last 7 days.
- **Every email is counted.** Vaundro keeps, per hour, how many emails were sent and how many couldn't be
  sent (counts only, never an address or a subject). `ALERT_EMAIL_FAILURES` failed sends in about an
  hour is an alert. That alert is sent through the same email, so it may not reach you while sending is
  broken; /ops shows the counts and the open alert either way. An outside uptime monitor is still the
  only check that doesn't depend on the server.
- **Support replies.** When a support request's reply is due within `ALERT_SUPPORT_HOURS` (4), each
  operator in `OPERATOR_EMAILS` (or `ALERT_EMAIL` when none are set) gets one email with the request's
  number, subject, deadline and a link to answer it: never the customer's words or address. One per
  deadline: a customer's new message sets a new deadline and a new reminder. A request past its
  deadline is an alert ([support.md](support.md#reminders)). This runs with the alert checks, so it
  needs `ALERT_EMAIL` and `BASE_URL` set.
- **Cost spikes.** Once a check, the last 24 hours are compared with the daily average of the 7 days
  before: hours transcribed (the worker's CPU time, the one thing a hosted server pays for per use) and
  emails sent (Resend's plans have daily and monthly limits). A day at `ALERT_SPIKE_FACTOR` times the
  average is an alert, but only above `ALERT_SPIKE_MIN_HOURS` hours or `ALERT_SPIKE_MIN_EMAILS` emails,
  so a quiet server isn't alarmed by its first busy day. Plans cap each workspace's hours, so a spike
  is server load, not a bill.
- **Late support requests.** A [support request](support.md) past its reply deadline is an alert: "N support
  request(s) past their reply time", with no names or subjects.

### Email bounces

A send that Resend accepts can still bounce later, or be reported as spam. Resend tells Vaundro through
a webhook:

1. In Resend, open **Webhooks**, **Add webhook**, endpoint `https://your-app.example.com/hooks/resend`,
   events `email.bounced`, `email.complained` and `email.failed`.
2. Copy the webhook's **signing secret** (`whsec_...`) into `RESEND_WEBHOOK_SECRET` and restart.

Vaundro reads only the event type and adds it to the hour's counts; the address and subject in the
event are never stored or logged. Over the last 24 hours, with at least 30 emails sent, 3% bounces or
0.1% spam reports is an alert (Resend reviews accounts at about 4% and 0.08%). Any spam report is an
alert while fewer emails go out. Without the secret, `/hooks/resend` answers 404.

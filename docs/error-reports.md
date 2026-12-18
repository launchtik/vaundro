# Error reports

Vaundro can send each error from the web app and the transcription worker to
[Sentry](https://sentry.io), an error-tracking service, with enough detail to find and fix it:
the kind of error, the lines of Vaundro's code it went through, the page's route pattern
(such as `/p/{project_id}/notes`), the version, the service and the time.

**It is off by default.** A server sends nothing until its admin sets `SENTRY_DSN`. Self-hosted
servers don't report to the Vaundro project; if you turn it on, reports go to your own Sentry
project.

[Alerts by email](alerts.md) tell you *that* something broke. Error reports tell you *what*
broke and where. They work separately: you can have either, both or neither.

## What is sent, and what never is

Before a report leaves the server, Vaundro rebuilds it from a short list of fields and drops
everything else (`app/error_reports.py`, tested in `tests/test_error_reports.py`).

Sent:

- the error's type and message, after cleaning (below), and the stack trace: file names, line
  numbers, function names and the lines of Vaundro's own code;
- the route pattern of the page or API call and its method (`POST`), never the address with
  its query;
- log lines at error level and the last few log lines before the error, cleaned the same way;
- the environment (`production`, `staging`, `demo`), the release, the service (`app`,
  `transcribe` or `cli`), the Python and system version.

Never sent: interview text, transcripts, highlights, notes, comments, reports, names, email
addresses, IP addresses, cookies, sign-in or other request headers, request bodies, query
strings, the values of variables in the stack trace, or anything about who was signed in.
Performance tracing is off (`traces_sample_rate` 0), Sentry logs and metrics are dropped, and
Vaundro adds no tracing headers to its calls to other services.

Error messages are cleaned before sending: only the first line is kept, database errors lose
the SQL and its parameters, web addresses are cut to their host, and email addresses, IP
addresses, text in quotes, long numbers and long keys or tokens are replaced with `[email]`,
`[ip]`, `'[text]'`, `[number]` and `[token]`. Code names in quotes (`"users_email_key"`) and IDs
like UUIDs stay, because they say what failed without saying anything about a person.

As a second layer, turn on Sentry's own settings in the project: **Settings → Security & Privacy
→ Prevent Storing of IP Addresses** and **Data Scrubber** (with **Use Default Scrubbers**).

## Turning it on

1. Make a project in Sentry (platform: FastAPI). Choose where Sentry stores your data when you
   create the organization; the hosted Vaundro uses the EU (Germany).
2. Copy the project's DSN from **Settings → Client Keys (DSN)**. Treat it like a password: don't
   post it anywhere public.
3. Set `SENTRY_DSN` on each service that should report. With Docker Compose, add it to `.env`:
   both the web app and the transcription worker read it. On Railway, add it under
   **Variables** on the web app service and on the transcription worker service.
4. Restart or redeploy. The log says `error reports on: environment ..., release ..., service ...`.
5. Send a test report: on the [operator dashboard](admin-dashboard.md) (`/ops`), press **Send a
   test error report**, or run `vaundro error-reports test` on the server. An error named
   `RuntimeError: Vaundro test error report` should appear in Sentry within a minute.

`SENTRY_ENVIRONMENT` and `SENTRY_RELEASE` are optional ([configuration.md](configuration.md#error-reports)).
Without them, the environment is `production`, or `demo` in the demo and `staging` on a staging
copy, and the release is `vaundro@` and the version, plus the commit on Railway.

## Turning it off

Remove `SENTRY_DSN` and restart. Nothing is sent after that. Reports already in Sentry stay
there until Sentry's retention for your plan removes them, or until you delete them in Sentry.

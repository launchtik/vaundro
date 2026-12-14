# Security

Vaundro holds customer interviews, so security reports get priority over
everything else on the project.

## Reporting a problem

Please report security problems privately by email to **hello@vaundro.com**,
with "Security" in the subject. Don't open a public issue, discussion or pull
request for them. The same address is in
[vaundro.com/.well-known/security.txt](https://vaundro.com/.well-known/security.txt).

It helps to include:

- what someone could do (read another workspace, sign in as someone else, …)
- the steps or a small script that shows it
- the version or commit you tested, and whether it was self-hosted, the demo
  or the hosted service

## What happens next

Vaundro is maintained by one person, so these are the honest timings:

1. You get a reply within 7 days saying whether the problem is confirmed.
2. A fix, or a plan for one, follows as soon as the problem is understood.
   You hear when it's ready and can check it before release.
3. The fix is released and a GitHub security advisory is published. It
   credits you unless you'd rather stay anonymous.

Please keep the details private until the fix is released, and tell us
before you publish anything about it.

## Testing rules

- Test against your own install or the public demo (demo.vaundro.com: made-up
  data, each visitor's copy deleted after 24 hours).
- Don't run load tests or automated scanners against the demo or the hosted
  service.
- Don't access, change or delete other people's data. If you reach some by
  accident, stop, don't keep a copy, and tell us.

## Supported versions

Only the latest release gets security fixes. Upgrading is described in
[docs/updating.md](docs/updating.md).

| Version | Security fixes |
|---|---|
| 0.1.x (latest) | Yes |
| Anything older | No |

Until 0.1.0 is released, fixes go to the `main` branch.

## How Vaundro protects your data

What the code does today, so you can check it before you trust it. The longer
version, with known limits, is at [vaundro.com/security](https://vaundro.com/security);
where data goes in each setup is at [vaundro.com/data](https://vaundro.com/data).

- **Passwords** are hashed with Argon2id. Sign-in is throttled per account and
  address.
- **Sessions and API tokens** are random secrets; only their SHA-256 hashes are
  stored. Sessions end after a fixed time and after a period of no activity
  (`SESSION_IDLE_MINUTES`). API tokens are read-only unless created with write
  access.
- **AI keys** saved in the web UI are encrypted with a key derived from
  `SECRET_KEY` and are never shown again, logged or exported; only the last
  four characters are displayed.
- **Access control**: every page and API route checks the person's role in
  the workspace (owner, editor, viewer). Someone who isn't a member gets a
  404, so they can't tell a workspace exists. Browser form posts must come
  from your own site.
- **Logs you can read**: an activity log (sign-ins, members, roles, keys,
  deletions) and a log of who opened each transcript, both kept for a year
  and protected against edits in the database.
- **Your data, your call**: owners can export a whole workspace and delete
  it; anyone can delete their own account.
- **Recordings** uploaded for transcription are kept in the database only until
  their transcript is made or the transcription fails, then deleted.

### What leaves your server

Vaundro has no telemetry, analytics or update checks. A self-hosted server
only connects out when you turn something on:

- **AI analysis**: the highlights or transcript text being analysed go to
  the AI provider you set up (Anthropic, Azure OpenAI or any OpenAI-compatible
  server), on your own key and under your own agreement with them. With a model
  on your own network, nothing leaves it. With no AI set up, nothing is sent.
- **MCP server** (only if you run it): whatever an assistant reads through it
  goes to that assistant and its provider.
- **`RAILWAY_AUDIT_TOKEN`** (only for installs on Railway): Vaundro reads
  Railway's audit log every 6 hours.
- **`HOSTED=true`** (only for the paid hosted service): payments go through
  Polar.
- **`TRANSCRIBE`** (off by default): the speech model files (about 1 GB) are
  downloaded once from the sherpa-onnx project's GitHub releases and checked
  against SHA-256 hashes pinned in the code. Recordings themselves are
  transcribed on your server and never sent anywhere.

Interviews, highlights and tags stay in your own Postgres database.

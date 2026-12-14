# Security

Vaundro holds customer interviews, so security reports get priority over
everything else on the project.

## Reporting a problem

Please report security problems privately by email to **hello@vaundro.com**,
with "Security" in the subject. Don't open a public issue or pull request for
them.

It helps to include:

- what someone could do (read another workspace, sign in as someone else, …)
- the steps or a small script that shows it
- the version or commit you tested, and whether it was self-hosted, the demo
  or the hosted service

Vaundro is maintained by one person. You'll get a reply within 7 days, and a
fix or a plan for one as soon as the problem is understood. Once a fix is
released, the advisory credits you unless you'd rather stay anonymous.

Please test against your own install or the public demo
(demo.vaundro.com, made-up data, reset regularly). Don't run load tests or
automated scanners against the demo or the hosted service, and don't access
other people's data.

## Supported versions

Only the latest release gets security fixes. Upgrading is described in the
README under [Upgrading](README.md#upgrading).

| Version | Security fixes |
|---|---|
| 0.1.x (latest) | Yes |
| Anything older | No |

## How Vaundro protects your data

What the code does today, so you can check it before you trust it:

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

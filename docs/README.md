# Vaundro documentation

Using the hosted service at app.vaundro.com? Start with [Using Vaundro on app.vaundro.com](hosted-guide.md).
Short answers to common questions are in the [FAQ](faq.md).

The rest is for people who run Vaundro on their own server. What Vaundro does with your data, and how it
is protected, is explained on the website: [security](https://vaundro.com/security),
[data and privacy](https://vaundro.com/data).

## Run it

- [Installation](installation.md): Docker Compose, the first account, HTTPS, without Docker
- [Configuration](configuration.md): every setting
- [Email](email.md): password reset links, the sign-up address check, billing notices
- [Notifications by email](notifications.md): mentions, replies and the research digest, and how people stop them
- [Updating](updating.md)
- [Backups and restoring](backups.md)
- [Webhooks](webhooks.md): signed calls to your own address when interviews, tags and reports change
- [Tagging rules](tag-rules.md): tag new highlights by their words, with no AI
- [Automations](automations.md): summaries on upload, urgent tag notices, review tasks and report notices, switched on by owners
- [Redacting sensitive details](redaction.md): take names, emails, phone numbers and account details out of an interview, with a preview first
- [Suggested tags](tag-suggestions.md): the AI proposes your existing tags for an interview; a person accepts each
- [Collections](collections.md): shared sets of highlights from any project
- [Recycle bin and version history](recycle-bin.md): bring back deleted work and earlier versions of reports
- [Keyboard shortcuts](keyboard-shortcuts.md): the keys for search, moving through highlights and interviews, and tagging
- [Alerts by email](alerts.md): hear when the site is down or a backup stops
- [Error reports](error-reports.md): send app and worker errors to Sentry, cleaned of personal details (off by default)
- [Operator dashboard](admin-dashboard.md): revenue, customers, usage and server health on one private page
- [Troubleshooting](troubleshooting.md)

## AI and transcription

- [External AI providers](ai-providers.md): Anthropic, OpenAI, Azure OpenAI, Bedrock and
  others through LiteLLM
- [Local AI](local-ai.md): Ollama, vLLM, LM Studio, llama.cpp; choosing a model
- [Transcription](transcription.md): turning recordings into transcripts on your own server
- [Search by meaning](search-by-meaning.md): finding what people said in other words, the built-in model or a workspace's own key
- [Search by meaning: model benchmark](semantic-search.md): small self-hosted embedding models against word search
- [The team's AI](team-ai.md): AI history, the team's AI instructions and question templates

## Bring your research in, and take it out

- [Imports and moving to Vaundro](imports.md): transcript files, call recorders, Dovetail
- [Workspace export and import](export-import.md): move a workspace between Vaundro servers,
  hosted or your own
- [Call recorder export formats](recorder-formats.md): details for each tool
- [Claude and MCP](mcp.md): read and quote your interviews from Claude Code, Claude Desktop or another assistant
- [API](api.md): the JSON API and tokens

## For maintainers

- [Hosted mode](hosted.md): plans and billing for the paid hosted service (off when
  self-hosting)
- [Releases and staging](releases.md): `main` goes to staging, the demo and the site; `live` to the hosted app
- [Railway template](railway-template.md)
- [Feature inventory](feature-inventory.md): what exists, with evidence, for the website and
  docs to agree with
- [Release checklist](release-checklist.md)
- [Website](website.md): how vaundro.com is built and published
- [Launch counts](analytics.md): what the public demo and vaundro.com may count (off when
  self-hosting)
- [Contributing](../CONTRIBUTING.md) and [security policy](../SECURITY.md)

## Keeping these pages right

- A new setting goes in `app/config.py` and in [configuration.md](configuration.md) together;
  `tests/test_docs.py` fails otherwise.
- A feature's status ("works", "experimental", "planned") comes from
  [feature-inventory.md](feature-inventory.md). Change it there first, then here and on the
  website.
- Each topic has one page. Other pages, the README included, link to it instead of copying it.

# Integrations

Workspace owners connect Vaundro to other tools at **Settings → Integrations** (`/w/{slug}/integrations`).
Integrations are on the Team and Business plans and on every self-hosted server. Every change an owner makes
is in the activity log. When a plan stops including integrations, nothing is deleted: connections are kept,
nothing is sent, and owners can still turn them off or remove them.

For your own tools, [webhooks](webhooks.md) send signed JSON to any https address.

## Slack

Posts a short message in a Slack channel when something happens in the workspace.

1. In Slack, add the **Incoming Webhooks** app to the channel and copy its address
   (`https://hooks.slack.com/services/...`). Only Slack incoming-webhook addresses are accepted.
2. Paste it on the Integrations page, give the channel a name for yourself, and pick the events:
   - an interview is added
   - a highlight is tagged
   - a report is published
   - a highlight gets the urgent tag, and a tag reaches the review threshold (these two post only while
     that [automation](automations.md) is on)
3. Press **Send a test**.

What goes to Slack: the event, the project, the interview or report title, the tag name and a link back to
Vaundro (when the server's `BASE_URL` is set). Interview and report text never go. A highlight's words go only
when **Include highlight quotes** is ticked, and events from private projects only when **Also post events from
private projects** is ticked.

The Slack address works for anyone who has it, so Vaundro stores it encrypted with `SECRET_KEY` and never shows
it again (pages and the activity log show a masked copy). To change it, remove the channel and add it again.

Messages share the webhook sender: they go out within seconds, are retried for about 4 days if Slack doesn't
answer, and a channel is turned off after 10 messages in a row fail. The last result shows on the page.

## Scheduled reports

Owners can email a report every week or every month from **Workspace settings → Integrations → Scheduled reports**.
Pick the report, how often, and who gets it: everyone who can see the report's project, or the workspace's owners
among them. The first email goes out at the next 03:00 UTC, then a week or a month on.

The email holds the report's title and links to the report, its PDF and its Markdown, never the report's text, so
people sign in to read it. A private project's report goes only to the people who can see that project, and only
to people with a confirmed email address. Each email has a stop link that takes that person off that report's
schedule without signing in. Server email must be set up (see [configuration](configuration.md)).

Team and Business on the hosted service. Off the plan nothing is sent and the schedule waits; owners can still
remove it.

## Notion export

An owner connects Notion once, then uses **Export to Notion** on any report's page to make a Notion page with the
report's summary, findings, quotes and sources, in the same order as the Markdown download.

1. In Notion, open Settings → Connections → Develop or manage integrations, make an **internal integration** for
   your Notion workspace, and copy its token.
2. Open the page the exports should go under, and share it with the integration (••• → Connections).
3. On the Integrations page, paste the token and the page's address (or id) and press **Connect Notion**.

The token is stored encrypted with `SECRET_KEY` and never shown again; only its last four characters are. Each
export makes a new page. Links in the page lead back to Vaundro and open only for people who can see the project.
Only workspace owners can export, and only api.notion.com is called. Team and Business on the hosted service.

## Google Drive import

People who can edit a project can import transcript files from their own Google Drive: Word (.docx), text (.txt),
.vtt files and Google Docs (fetched as .docx). On the project page, open **Upload transcripts** and choose
**Import from Google Drive**, sign in with Google, tick up to 20 files and press **Import**. The files are added
like an upload, with the same duplicate check and preview.

Vaundro keeps nothing from Google but the files chosen. The short-lived access token Google gives (under an hour)
sits in an encrypted, HTTP-only cookie tied to the person; nothing about the Google account is stored. Team and
Business on the hosted service.

### Setting it up on your server

It is off until the server has a Google OAuth client:

1. In Google Cloud, make a project, turn on the **Google Drive API**, and set up the OAuth consent screen.
2. Make an OAuth client of type **Web application** with the redirect URI
   `<BASE_URL>/integrations/google/callback` (for example `https://research.example.com/integrations/google/callback`).
3. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `BASE_URL` on the server ([configuration](configuration.md)).

Vaundro asks for the `drive.readonly` scope. Google treats it as a restricted scope: until Google verifies the app,
only test users you add on the consent screen can sign in, and they see an "unverified app" warning.

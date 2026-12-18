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

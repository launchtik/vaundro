# Automations

Automations are ready-made: a workspace owner switches one on and Vaundro does the work when it happens, with no
webhooks to wire up. They come with the Team and Business plans and with every self-hosted install.

Find them at **Settings → Automations** (`/w/<workspace>/automations`). Only owners can open the page: editors and
viewers get "forbidden", and people outside the workspace get "not found". Every change is in the activity log.

| Automation | What it does | Needs the workspace's own AI key |
| --- | --- | --- |
| Summary on upload | Each new interview gets an AI summary with key points and exact quotes, shown on its page | Yes |
| Suggested tags after transcription | A recording transcribed on the server gets [suggested tags](tag-suggestions.md) to accept or reject | Yes |
| Notify on an urgent tag | When a highlight gets the tag you chose, the people you chose get a notice | No |
| Review task when interviews share a theme | When a tag comes up in 5 interviews of a project (you choose the number), the person you chose gets a task with links to them | No |
| Notice when a report is published | When someone marks a report published, the people you chose get a notice | No |
| Friday digest | The weekly [research digest](notifications.md); the page links to its settings, where you pick the day | No |

## The AI automations

**Summary on upload** and **Suggested tags after transcription** run only when they are switched on **and** the
workspace has its own AI settings ([AI providers](ai-providers.md): its own key, or its own AI server). They never
use the server's key. Until a key is added the page says so, and new interviews are left alone.

- Summary on upload covers every new interview, however it arrives: pasted, uploaded, imported or transcribed. Up
  to 50 interviews from one upload are summarized. The work is queued with the interview and done by a background
  thread a few seconds later, so the summary appears on the interview's page shortly after. The page lists the
  last 10 runs, with the reason when one failed.
- Suggested tags after transcription covers recordings transcribed on the server. If **Suggest tags for new
  interviews** is already on for the workspace, that covers recordings too, so nothing is asked twice.
- Switching an automation off stops work that is still waiting.

## Notices

Notices go to people's [inbox](comments.md) and, by the usual [email rules](notifications.md), by email. Each person
can turn off "When a workspace automation tells me about…" in their email settings. Emails name the project and
the tag or report and link to Vaundro. They include a highlight's words only when the owners allowed quotes in
emails. A person gets at most one email of each kind per project every 15 minutes; the inbox still gets every
notice.

- **Who is notified**: workspace owners, everyone who can see the project, or one person. Only people who can see
  the project ever get a notice, so a private project's highlights and reports stay with the people on it.
- The person whose own action set off a notice (tagging a highlight, publishing a report) isn't told about it.
- An urgent tag notice comes once per highlight, even if the tag is taken off and put back. The tag can come from a
  person, an import or a [tagging rule](tag-rules.md).
- A report published notice comes once per report and person.
- A review task comes once per tag and project, when the tag reaches the number of interviews (or the next time
  it's used, if it was already past it when the automation was switched on). It lists the interviews and opens the
  project's highlights with that tag. With no person chosen, the workspace's owners get it.

## Plans, exports and imports

When a hosted plan stops including automations, the settings are kept but nothing fires. Owners can still switch
automations off.

Automation settings aren't in a [workspace export](export-import.md): they spend the AI key and notify people, so
owners switch them on again on the new server. Importing an export, and the public demo, never set off an
automation.

## For self-hosters

The AI work runs in a background thread in the app (`AUTOMATIONS_BACKGROUND`, on by default; see
[configuration](configuration.md)). A transcription worker running as its own service queues the work; the app
does it.

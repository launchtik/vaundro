# Suggested tags

The AI reads one interview and proposes which of your existing tags fit which passages. Nothing is tagged until
an editor accepts a suggestion. It runs on the workspace's own AI key ([ai-providers.md](ai-providers.md)), on
every plan, and on self-hosted servers once AI is set up.

This is different from [tagging rules](tag-rules.md), which tag highlights by their exact words and use no AI.

## Asking for suggestions

Open an interview and expand **Suggested tags** under the summary. **Suggest tags with AI** sends the interview to
the provider. A minute later the panel lists passages, each with the tags proposed for it and a short reason.

- The AI only picks from tags the project can use: workspace tags and the project's own tags. It never makes a
  new tag. A project with no tags gets a message saying to add a few first.
- Every quote is checked against the interview. A suggestion whose words aren't in the interview, or whose tag
  doesn't exist, is dropped and never shown.
- A passage inside an existing highlight is suggested for that highlight. A highlight is never offered a tag it
  already has.
- Speaker labels ("Mina:") are left out of the quoted words.

## Accepting and rejecting

- **Accept** puts the tag on the highlight. Where there is no highlight yet, one is made from the quoted words
  and marked as suggested. Tagging rules and webhooks treat it like any other new highlight.
- **Reject** drops the suggestion. The same tag is never suggested for the same words again, so asking twice
  only brings new suggestions.
- **Reject all** rejects every suggestion still waiting on that interview.
- If the interview was edited after the suggestion was made, accepting finds the words where they are now. If
  they're gone, the suggestion can only be rejected.

Each project with suggestions waiting shows **Suggested tags** on its page, which opens a review page of every
waiting suggestion, interview by interview. Editors and owners see suggestions and decide on them. Viewers see
neither. Private projects stay private: only people on the project see its suggestions.

## New interviews

On the workspace page, under **AI settings**, an owner can turn on **Suggested tags on new interviews**. Each new
interview (pasted, uploaded, imported through the API or transcribed) is then sent to the provider once, without
anyone pressing a button, and its suggestions wait for review. It is off by default, because it spends the
workspace's AI key and sends interview text to the provider without a click. Turning it on or off is in the
activity log.

Runs wait in a queue and a background thread works through them, a few at a time. A run that was queued before the
switch was turned off is not sent. Interviews loaded from a workspace import, and everything in the demo, are
never queued.

## What is sent

The interview's text with its title, participant and date; the names and descriptions of the tags the project can
use (up to 300); and the interview's existing highlights with their tags. The workspace's team AI instructions are
added, as for every AI feature ([team-ai.md](team-ai.md)).

## API

Under `/api/v1`, with an editor's token:

- `GET /projects/{id}/tag-suggestions` waiting suggestions (`?transcript_id=` for one interview).
- `POST /projects/{id}/transcripts/{tid}/ai/tag-suggestions` asks now; returns the run and its new suggestions.
- `POST /projects/{id}/tag-suggestions/{sid}/accept` returns the suggestion and the highlight's id.
- `POST /projects/{id}/tag-suggestions/{sid}/reject`.
- `GET` and `PUT /workspaces/{id}/tag-suggestions` with `{"new_interviews": true}`; changing it needs an owner.

Suggestions aren't in workspace exports. Accepted ones are, as the tags they added.

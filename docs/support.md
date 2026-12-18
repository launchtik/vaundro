# Help and support requests

Vaundro explains its own errors where they happen, and customers of a hosted server can ask the operator for
help from inside the app.

## Help where the error happens

When an AI request fails (your own key is rejected, has no credit, is rate limited, names a model the provider
doesn't have, or the provider is down) or a recording fails to transcribe, the message on the page comes with
what it means and what to try. The same explanations are on one page at `/help`, which anyone can open.

The explanations live in `app/help.py`. AI errors carry a topic key (`AIError(..., help="ai-no-credit")`);
the API's JSON error includes `help` and `help_url` when there is one. Failed recordings are matched by the
words of their stored error. When you add a new error message, add a topic for it (the tests check that every
key raised exists and that every transcription failure has a topic).

## Support requests

Signed-in users open a request at `/support/new`. The form first shows the help topics for the kind of
problem they chose, so common fixes come before a request. A request holds only what the customer writes:
nothing from their workspaces is attached. They can link it to one of their own workspaces, which tells the
operator which plan they're on.

Customers see their requests and every reply at `/support`. Each request is:

| Status | Customer sees | Meaning |
| --- | --- | --- |
| `open` | Waiting for us | The operator owes a reply, by `reply_due_at` |
| `waiting` | Waiting for you | The operator replied and asked something; no deadline |
| `resolved` | Resolved | Done. Writing again opens it again |

A reply is due `SUPPORT_REPLY_HOURS` (24) after the customer writes, or `SUPPORT_PRIORITY_REPLY_HOURS` (8) when
the linked workspace is on the Business plan. A second message from the customer keeps the earlier deadline.
Each account can open 10 requests and send 60 messages a day.

## Operator side

Operators (`OPERATOR_EMAILS`, with two-factor sign-in on, as for [the admin dashboard](admin-dashboard.md))
answer at `/ops/support`. The queue shows what's late first. Replying can leave the request waiting on the
customer, resolve it, or keep it open with a fresh deadline. Saved replies are at `/ops/support/templates`;
five are added by migration 0040 and can be changed. Opening a request is recorded in the audit log.

New requests and customer replies email every operator with the subject, who wrote and the deadline, and a link.
Replies email the customer a link. The words of a request are never put in an email. Nothing is emailed
unless email and `BASE_URL` are set up ([email.md](email.md)).

## Reminders

`ALERT_SUPPORT_HOURS` (4) before a reply is due, the operators get one email per deadline with the request's
number, subject and a link ([alerts.md](alerts.md#automatic-responses)). When a request passes its deadline, the
server's alert check emails `ALERT_EMAIL` how many requests are late, never whose or what about. `app/support.py` also has `overdue(db)`,
`due_within(db, hours)` and `mark_reminded(db, ticket)` (False when a reminder was already sent for this
deadline) for anything that reminds per request.

## Not included

Requests are not exported with a workspace and are deleted with the account. Attachments, a public
status page, and customer satisfaction scores aren't built.

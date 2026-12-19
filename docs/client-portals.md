# Client portals

For agencies and consultants: publish research reports to a client, and let the client's people read them and
comment, without making them members of your workspace. On the hosted service this is part of the Business plan;
self-hosted servers have it.

## Set one up

1. Workspace settings → **Client portals** (`/w/{workspace}/portals`). Only owners see this page.
2. **Make portal** with the client's name.
3. **Invite** the client's people by email. Each gets a sign-in link that works once, for 7 days. When email is set
   up the link is emailed; it is also shown to you once, so you can send it yourself.
4. **Publish** the reports the client should read. While the workspace needs approval before publishing
   (Report approval in workspace settings), only approved reports can be published, and a published report that
   changes is held from the client until it is approved again.

## What clients see

Clients sign in at `/portal` with an emailed link (no password; they can ask for a new link at `/portal/login`,
valid for 30 minutes). They see the list of reports published to them and each report as a shared link shows it:
findings and quotes, with participants as "Participant 1" and interviews as "Interview S1". They never see
interviews, projects, search, AI, the API or MCP: a portal account is not a user of the server, and its cookie is
only read by `/portal` pages.

They can comment on a published report. Comments go into the report's own discussion in the workspace (shown as
"Name (Client)"), and into the inbox of the portal's maker, whoever published the report and the workspace's
owners, with an email when they get reply emails. Clients see only comments written in their own portal, not the
team's discussion.

## Taking things back

- **Take out** a report, **Remove** a person or **Close portal**: it works on the client's next click. A closed
  portal can't be opened again; make a new one.
- Deleting a report (or its project) takes it out of every portal. Restoring it from the recycle bin doesn't
  publish it again.
- If the plan stops including portals, every portal stops opening at once; they open again with the plan.

## Logs

Every time a client opens a report is listed under **Every view** on the portal's page. Owner actions (portal
made or closed, person invited or removed, sign-in link sent, report published or taken out) are in the activity
log.

## Moving servers

Portals, their people and the view log stay on the server (`app/export.py` `NOT_EXPORTED`). Clients' comments
are exported with the report's other comments.

## Terms

The terms of service cover portal users in section 2, "Client portal users", and the privacy policy in §1.

## Not built yet

- Showing participant names to a client (shared links can; portals always hide them).
- Replying to a client from the workspace in a way the client sees.

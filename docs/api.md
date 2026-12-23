# API

Everything you can do with research in Vaundro's pages, you can also do through its JSON
API: workspaces, projects, transcripts, highlights, tags, search, exports, logs, the Dovetail
import, AI and recordings. Members, invites, API tokens and passwords are managed in the web
pages and the `vaundro` command only.

The full reference, with every endpoint and field, is on your own server at **`/docs`**
(OpenAPI). Every address below starts with `/api/v1`.

## Signing in

Create a token under **Account** and send it in a header:

```sh
curl -H "Authorization: Bearer vd_..." https://research.example.com/api/v1/me
```

- A **read** token can only read. A **write** token can also change things.
- A token sees the workspaces its account sees, with that account's role in each: a viewer's
  write token still can't edit.
- Only a hash of the token is stored, so copy it when you create it. Delete it under
  **Account** when you no longer need it.
- Token creation and deletion are written to the activity log; every transcript read
  through the API is written to the transcript access log.
- On Vaundro's hosted plans, each token can make 60 (Starter), 120 (Team and the free trial) or
  300 (Business) API and MCP requests a minute, the highest of its account's workspaces' plans.
  Past that, requests get `429` with a `Retry-After` header in seconds. Self-hosted servers have
  no limit.

### Service accounts

For scripts and other tools, an owner can add a **service account** under **Members**, then
**Service accounts**: a member of one workspace with a name, a role (editor or viewer, never owner)
and its own API tokens. It can't sign in to the web app, can't join another workspace, gets no
email, and is listed apart from people. Its tokens work like anyone's and stop working the moment
they're revoked or the account is removed; both are written to the activity log. A workspace can
have 20. On the hosted service they're part of the Business plan, and an editor service account
counts against the plan's editors.

From a browser session, pages can also call the API; writes must come from the same site.

## Examples

List your workspaces, then a workspace's projects:

```sh
curl -H "Authorization: Bearer $TOKEN" $URL/api/v1/workspaces
curl -H "Authorization: Bearer $TOKEN" $URL/api/v1/workspaces/WORKSPACE_ID/projects
```

Each project has `private`. A private project is seen only by the workspace's owners and the
people added to it, so other accounts don't get it in lists, searches or tag counts, and its
own routes answer 404 for them. Who can see a project is changed on its page under Project
settings.

Add a transcript to a project (with a write token):

```sh
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  $URL/api/v1/projects/PROJECT_ID/transcripts \
  -d '{"title": "Interview with Hana", "participant": "Hana", "interview_date": "2027-01-12",
       "body": "Interviewer: How do you do invoicing today?\nHana: Mostly in a spreadsheet."}'
```

Upload a transcript file (`.vtt`, `.srt`, `.docx`, `.txt`, `.md`, `.json`, `.csv`):

```sh
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@interview.vtt \
  $URL/api/v1/projects/PROJECT_ID/transcripts/upload
```

Text that is already in the project is refused with 409, so nothing is added twice by
accident; send `allow_duplicate` (`"allow_duplicate": true` in JSON, `-F allow_duplicate=true`
for a file) to add it anyway. `.../transcripts/upload-batch` uploads many files as one import
that can be undone; see [imports.md](imports.md#in-the-api).

Search a workspace:

```sh
curl -G -H "Authorization: Bearer $TOKEN" --data-urlencode "q=bank connection" \
  $URL/api/v1/workspaces/WORKSPACE_ID/search
```

Ask a question across projects (Team and Business on the hosted service; leave out `project_ids`
to use every project you can see):

```sh
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  $URL/api/v1/workspaces/WORKSPACE_ID/ai/ask \
  -d '{"question": "What complaints keep coming up?", "project_ids": ["PROJECT_A", "PROJECT_B"]}'
```

The answer has `citations` (each with its project, interview and whether the quote was found
word for word), `projects` (quotes, interviews and participants per project), `scope` and
`limitations`. Earlier answers are at `GET /api/v1/workspaces/WORKSPACE_ID/ai/answers`.

Weigh the evidence for a claim, or for a decision note (editors and owners; bring your own key):

```sh
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  $URL/api/v1/workspaces/WORKSPACE_ID/ai/evidence \
  -d '{"claim": "Pricing is the main reason teams churn", "project_ids": ["PROJECT_A"]}'
```

Send `decision_id` instead of (or with) `claim` to weigh a decision note; its project is always
read. The check has `evidence` (each quote with `stance`, `basis` explicit or inferred, and
whether it was found word for word), `contradictions` (two cited quotes each), `interviews`
(counts per group, including interviews read in full that didn't discuss the claim) and
`limitations`. These are counts of interviews, not a survey. Earlier checks are at
`GET /api/v1/workspaces/WORKSPACE_ID/ai/evidence`.

Download a workspace export, and import one into an empty workspace (owners;
[export-import.md](export-import.md)):

```sh
curl -H "Authorization: Bearer $TOKEN" -o export.zip $URL/api/v1/workspaces/WORKSPACE_ID/export
curl -H "Authorization: Bearer $TOKEN" -F file=@export.zip \
  "$URL/api/v1/workspaces/WORKSPACE_ID/import?dry_run=true&add_members=true"
```

Leave out `dry_run=true` to import. A file that can't be imported gets `422` and nothing is
written.

## Answers and errors

- `401`: no token, or the token isn't valid.
- `403`: you're a member, but your role doesn't allow this.
- `404`: the item doesn't exist, or you're not a member of its workspace (Vaundro doesn't
  say which).
- `413`: the text is too long for one AI request (`AI_MAX_INPUT_CHARS`).
- Errors come as `{"detail": "..."}` with a message meant for people.

## Health checks

- `GET /healthz` answers `{"status": "ok"}` when the app can reach its database. Use it for
  uptime checks and load balancers.
- `GET /healthz/railway-audit` shows whether copying Railway's audit log is working (only
  times and counts).

Vaundro is at version 1.0, and a new version such as 1.1 can still change the API.
Read [CHANGELOG.md](../CHANGELOG.md) before you update.

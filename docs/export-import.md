# Workspace export and import

An owner can download a whole workspace as one zip file and load it into a workspace on
another Vaundro server: from the hosted service to your own server, from your own server to
the hosted service, or between two servers you run. Both are in **Workspace settings**, and
both work on every plan.

To move a whole server at once, with every workspace and account, use a database backup
instead ([backups.md](backups.md)).

## What's in an export

| In the zip | What it holds |
|---|---|
| `workspace.json` | The workspace, its members and roles, tags, projects, AI settings (provider, model and server, never the key), answers asked across projects, evidence checks, each member's saved searches, and the workspace's own report templates |
| `manifest.json` | The format version, counts, and a SHA-256 checksum of every other file |
| `tags.csv` | Every tag, its scope and how many highlights carry it |
| `projects/<name>/project.json` | Who may see the project if it's private, transcripts with timed segments, highlights with their tags, saved AI results, reports with findings and quotes, decision notes with evidence, links and history, and comments with who wrote them and who they mention |
| `projects/<name>/highlights.csv` | One row per highlight, for spreadsheets |
| `projects/<name>/transcripts/` | Each transcript as plain text |
| `README.txt` | The same layout, for whoever opens the zip |

People are named by email address in the export, because ids from one server mean nothing on
another.

### Scheduled exports

On **Workspace settings → Scheduled exports** an owner can have the export made every week or
every month (around 03:00 UTC). The newest 4 are kept on the server for owners to download, and
older ones are deleted. Owners can also ask for an email when a new one is ready; the email holds
a link to the page, never anything from the workspace. Each scheduled run and each download is in
the activity log, and the interviews in it are in the transcript access log. Turning it off
deletes the kept exports. On the hosted service this is on the Team and Business plans; the API
is `GET` and `PUT /api/v1/workspaces/{id}/export-schedule`.

### What's never exported

- **Secrets**: AI keys, passwords, two-factor secrets and recovery codes, API tokens, sign-in
  sessions, invite links, email sign-in links and links that share a report outside the
  workspace (and their view log). They stay on the server that has them.
- **Recordings**: Vaundro doesn't keep recordings. Audio is deleted once it's transcribed, so
  there's nothing to export. A transcript's link to where its recording lives (its recording
  URL) is exported.
- **The server's own records**: the activity log and the transcript access log stay on the
  server where things happened (the import adds its own entries on the new server). So do
  billing, usage counts, backup records and each person's notification inbox.
- **The recycle bin and earlier versions**: deleted items waiting in the recycle bin, and the
  earlier versions of reports and decision notes, stay on the server. The export holds
  everything as it is now; restore an item from the bin first if you want it exported. On
  the new server, version history starts from the imported text.

`app/export.py` lists every table it leaves out, with the reason, and a test fails if a new
table is neither exported nor on that list.

## Importing

An import goes into an **empty workspace**: one with no projects, tags, saved searches or AI
answers yet. It never mixes with or overwrites research that's already there. On the hosted
service, create the workspace (and choose its plan) first, then import into it.

1. Open the new workspace's **Settings** and find **Import**.
2. Choose the export's zip file and select **Check the file**. Vaundro reads the whole file
   and shows what it would bring in. Nothing is written yet.
3. Choose the file again and select **Import**.

Vaundro checks everything before it writes anything. If any part of the file is wrong, nothing
is imported and the page says what's wrong. It refuses:

- a file that isn't a Vaundro workspace export, or is damaged;
- a format-2 export whose files don't match their checksums (it was edited or damaged after
  export; export it again from the original server);
- an export from a newer Vaundro than this server (update this server first,
  [updating.md](updating.md));
- a zip larger than `IMPORT_MAX_MB` (500 MB by default), or one that would unpack to more than
  2 GB.

Exports in the older format 1 (made before December 2026) import too, but that format didn't
keep who could see private projects, saved searches or @mentions.

### Members and private projects

- You become the importing workspace's owner as usual. Other members are added **only if you
  tick** "Add the export's members who already have an account here", and only people who
  already have a confirmed account on this server. Nobody is invited or emailed.
- On the hosted service, if the plan has no room for another editor, that person joins as a
  viewer and gets their role back when there is room, as for any other member.
- People without an account here are listed after the check. Their comments keep their name,
  shown as written by them; they can sign up and be invited later.
- **Private projects stay private.** Only the people on the project's list in the export who
  are members here can see it, as well as owners. Nobody else is added to it.
- Saved searches come back for the members who were added. @mentions come back for members;
  nobody gets a notification for an old mention.

### Ids

Projects, interviews, highlights and the rest keep their ids when this server doesn't have them
yet, so links such as `/w/<workspace>/p/<id>` keep working. When an id is already taken (for
example, importing a copy back into the same server), it gets a new one, and every reference
inside the export, including those inside saved AI results, follows it.

### AI settings

The provider, model and server come back if the new workspace has no AI set up yet. The key
never does: enter it again under **AI settings**. A local or private-network AI server isn't
set up on the hosted service, the same rule as when you set one by hand.

## The API

Owners can do both with an API token:

```sh
# Export
curl -H "Authorization: Bearer $TOKEN" -o export.zip $URL/api/v1/workspaces/WORKSPACE_ID/export

# Check an export against an empty workspace (writes nothing)
curl -H "Authorization: Bearer $TOKEN" -F file=@export.zip \
  "$URL/api/v1/workspaces/WORKSPACE_ID/import?dry_run=true&add_members=true"

# Import it
curl -H "Authorization: Bearer $TOKEN" -F file=@export.zip \
  "$URL/api/v1/workspaces/WORKSPACE_ID/import?add_members=true"
```

The answer has `imported`, a one-line `summary`, `counts`, the members added, added as viewers
(`members_paused`), without an account here (`members_not_on_this_server`) and not added
because `add_members` was false (`members_not_added`), `ids_replaced` and `notes`. A file that
can't be imported gets `422` with the reason in `detail`, and nothing is written.

Both the export and the import are recorded in the activity log.

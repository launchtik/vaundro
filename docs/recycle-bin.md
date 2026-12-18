# Recycle bin and version history

## Recycle bin

When someone deletes a project, an interview, a highlight, a tag, a report or a
decision note, it goes to the workspace's recycle bin and stays there for 30
days. Editors and owners open it from **Recycle bin** in the sidebar, under the
projects. Anything in it can be restored as it was:

- An interview comes back with its highlights, their tags and notes, and the
  comments on all of them.
- A project comes back with everything in it.
- A tag goes back on the highlights it was on.
- Quotes in reports and decision notes that used a deleted highlight point at it
  again, and a decision note's link to a deleted report comes back with the
  report.

Some things wait for something else: a highlight whose interview is in the bin
too comes back after the interview does, and the page says so. A tag can't come
back while another tag has its name; rename that one first.

Saved answers to questions asked across projects are not kept: an answer that
drew on a deleted project is removed with it, and asking again after a restore
makes a new one.

While something is in the bin it is gone from the app: it doesn't show up in
search, counts, AI analysis, MCP, the API or the workspace export. The bin itself
and the earlier versions of reports, decision notes, interviews and tags aren't in a workspace export
either: the export holds everything as it is now ([export-import.md](export-import.md)).

**Who sees what.** Viewers don't see the bin. Items from a private project are
only shown to the people who can see that project (workspace owners and the
project's members), even after the project itself is deleted.

**Deleting for good.** Editors can delete one item for good from the bin, for
example when a participant asks for their interview to be removed. Owners can
empty the whole bin. Both are in the activity log, as are restores and the
items the clean-up removes when their 30 days are up. The clean-up runs every
hour and whenever someone opens the bin.

Deleting the workspace deletes its bin with it. Copies in backups are not
touched by the bin: they expire on their own schedule (see
[backups.md](backups.md)).

**Self-hosting.** `BIN_DAYS` sets how long things stay ([configuration.md](configuration.md)).
`BIN_DAYS=0` turns the bin off, so deleting deletes straight away, as before.

**API.** `GET /api/v1/workspaces/{id}/bin` lists what an editor can see,
`POST /api/v1/workspaces/{id}/bin/{entry}/restore` restores one (409 with the
reason if it can't come back yet), and `DELETE /api/v1/workspaces/{id}/bin/{entry}`
deletes one for good. Deleting through the API puts things in the bin the same
way the web pages do.

On the hosted service the recycle bin is on every plan. A workspace that is
read-only because of its plan (the plan ended, or it is an extra workspace a
smaller plan doesn't cover) can still restore things from the bin and delete
them for good. Items still leave the bin for good when their days are up,
whatever the plan, so a read-only workspace doesn't have to pay again to get
back something it deleted by mistake.

## Version history

Reports and decision notes keep their earlier versions. Open **Version
history** on a report, or the link under a decision note's history.

A version is saved whenever the text, findings, quotes, evidence or linked
reports change. One person's edits within ten minutes count as one version, so
the list reads as sittings rather than keystrokes. Each entry says when, who
and what changed ("Summary changed. 1 finding removed."). Open one to read the
report or note as it was then.

Editors can restore a version. The text and the findings, quotes, evidence
and links come back as they were then, with the same ids, so links to a
finding keep working. What the item said just before is saved as a version
first, so a restore can be undone. A decision's status and owner are not part
of its versions; they have their own history on the note and stay as they are.

Each report and note keeps its newest 200 versions. Versions go into the
recycle bin with their report or note and come back with it.

On the hosted service, seeing and restoring versions is on the Team and
Business plans. Versions are kept on every plan, so a workspace that moves up
sees its history from before. Self-hosted installs have it all.

### Interviews and tags

Interviews keep earlier versions of their text, details (title, participant,
date, recording link) and line times. Open **History** next to the transcript
heading. Restoring a version puts that text back and moves each highlight onto
the same words in it. A highlight whose words aren't in that text, or appear in
it more than once, keeps its quote but loses its place, the same as after a
correction. Quotes that AI answers and summaries cited are moved the same way,
or shown as changed. Each interview keeps its newest 60 versions.

Tags keep earlier versions of their name, colour, description and which
highlights carry them. Open **History** next to a tag on the project page.
Restoring a version changes tagging only in projects you can see, and only on
highlights that still exist; private projects you aren't on are left as they
are. If another tag has taken the old name since, the restore stops and says so.

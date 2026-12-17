# Comments, mentions and the inbox

Anyone who can see a project can talk about its research where it sits: on a
highlight, an interview, a report or a decision note. Write a comment, reply to
one, and type `@` with someone's name to tell them.

## Where comments go

- **Highlights**: each highlight on an interview shows how many comments it has.
  Choose **Comment** (or the count) to open the highlight on its own page, with
  its discussion under the quote.
- **Interviews**: under the transcript, for the interview as a whole.
- **Reports** and **decision notes**: at the bottom of the page.

Replies go one level deep. A reply to a reply joins the same thread.

Viewers can comment and reply as well as editors and owners. You can edit your
own comments; edited ones say so. You can delete your own comments, and a
workspace owner can delete anyone's (that shows in the audit log). A deleted
comment with replies leaves a short "deleted" line so the replies still read.
Deleting a highlight, interview, report or decision note deletes its comments;
restoring it from the recycle bin ([recycle-bin.md](recycle-bin.md)) brings them back.

A highlight, interview, report or note can hold up to 500 comments, replies
included. A comment can be up to 5,000 characters.

## Mentions

Type `@` followed by a person's name or email address, for example
`@Priya Rao` or `@priya@example.com`. The **Mention** menu under the box puts
the right text in for you. Only people who can see the project can be
mentioned: on a private project, that is the workspace owners and the people
added to it. Mentioning someone who can't see the project does nothing.

When two people in the workspace share a name, `@` and that name mentions
nobody, and the page tells you so. Use their email address instead; the menu
offers it.

## The inbox

**Inbox** in the sidebar lists what needs you, with a count of new items:

- someone mentioned you in a comment,
- someone replied in a thread you wrote in,
- someone made you the owner of a decision note.

Opening an item marks it read and takes you to the comment or note. **Mark all
as read** clears the count. If you lose access to a project (it is made private
without you, or you leave the workspace), its items leave your inbox.

Each of these can also come by email, and an owner can turn on a weekly research
digest: see [Notifications by email](notifications.md).

## Plans

Comments and mentions are on every self-hosted install, and on the Team and
Business plans of the hosted service. On Starter, or once a hosted plan has
ended, existing comments stay readable and can be deleted, but new comments and
edits are not saved.

## Export

The workspace export (`project.json`, under `comments`) holds each comment: what
it is on (`on`, `on_id`), the comment it replies to, the author's email address,
the words, when it was written and edited, and whether it was deleted.

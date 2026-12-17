# Notifications by email

Everything that reaches your [inbox](comments.md#the-inbox) can also come by email, and a workspace
owner can turn on a research digest that sums up what's new. Both need the server to send email
([docs/email.md](email.md)). Without it, the inbox still works and these settings do nothing.

## What you get

By default you get an email when:

- someone mentions you in a comment,
- someone replies in a discussion you wrote in,
- someone makes you the owner of a decision note.

Each email says who did what and in which project, with a link to the item in your inbox. At most one
email per discussion every 15 minutes: if a discussion is busy, the inbox has every comment and your
mailbox gets the first. Accounts whose address hasn't been confirmed get no email.

**Account → Email settings** (or the link on the Inbox page) turns each kind on or off, and the digest
for each workspace that has one.

## What's in an email

By default, emails name the project, the person, the report or decision note, and tags, with counts and
links. They leave out comment text, highlight quotes and interview names: those stay in Vaundro, behind
your sign-in.

A workspace owner can allow them under **Settings → Email → Let emails include comment text and
highlight quotes**. Then mention and reply emails include the comment (up to 500 characters), and the
digest lists new interviews by name and quotes up to three new highlights per project. The change is
recorded in the activity log.

## Stopping emails

Every notification email and digest ends with two links: your email settings, and one that stops that
kind of email (mentions, replies, decision notes, or that workspace's digest). The stop link works
without signing in. It asks first, then stops it with one click. The emails also carry the standard
`List-Unsubscribe` headers, so a mail app's own **Unsubscribe** button stops them straight away
(one-click unsubscribe, RFC 8058).

A stop link only changes the email settings of the person it was sent to, and only the one kind it
names. Turn things back on under **Email settings**.

## The research digest

Off until a workspace owner turns it on under **Settings → Email**. The owner chooses:

- **To**: everyone in the workspace, owners and editors, or owners only;
- **How often**: every week or every two weeks;
- **On**: which day of the week. It goes out from 06:00 UTC (15:00 in Seoul, 07:00 in London, 01:00 in
  New York).

For each project with something new since the last digest it lists:

- how many new interviews, highlights, reports and decision notes;
- the tags used most on the new highlights, each with how many highlights, interviews and participants
  they come from, as in the tag lists;
- tags that are back after a quiet month: used again after four weeks or more without a new highlight;
- how many decision notes are still proposed, naming the ones you own.

Each person only sees projects they can open, so a private project is in its members' and the owners'
digests only. If nothing is new in the projects someone can see, they get no email that week. The
settings page shows the date of the next digest, and **Email me a preview** sends the owner who presses
it the digest as it would go out now.

The server checks once an hour. If two servers run, or one restarts, each person still gets each digest
once.

## Plans

On a self-hosted server everything here is available once email works. On the hosted service, email
for mentions and replies comes with comments (Team and Business), and the research digest is on the Team
and Business plans. When a plan ends, the digest stops; turning it back on needs the plan again.

# Research reports

A report gathers chosen highlights into something you can hand to the rest of the
team: what you set out to learn, what you found, the quotes behind each finding,
the quotes that cut against it, and what you suggest doing next.

Open a project and choose **Reports**. Editors can start, change and delete
reports. Viewers can read them and download the PDF or Markdown.

## What a report holds

- **Summary, objectives, limitations, recommendations**: plain text you write.
- **Findings**, in the order you choose. Each finding has its own quotes, marked
  as evidence for it or evidence against it.
- **Quotes** that sit under no finding, for material you want in the report
  without a claim attached.
- **Participants**: worked out from the quotes, one row per person, with the
  interviews they appear in.
- **Sources**: one numbered entry (S1, S2, …) per interview, in reading order.

Every finding and the report as a whole show the same count as the rest of the
app, for example *5 highlights · 3 interviews · 2 participants*, so one talkative
participant can't pass for many. Evidence against a finding is counted on its own.

## Citations

Each quote links to its place in the interview transcript, with the passage
marked, and to the team's own recording at that moment when the interview has a
recording link. In the PDF the source numbers and interview names are links back
into Vaundro; they open only for people who can see the project.

When you add a quote, its words, interview title, participant and date are copied
into the report. If the highlight is later deleted, the report keeps the quote as
it was, marks it as removed and leaves it out of the counts.

## PDF

**Download PDF** on a report builds an A4 PDF on the server. It uses fonts that
ship with Vaundro (Literata and IBM Plex Mono, both under the SIL Open Font
License, in `app/fonts/`), so it looks the same on every install.

Those fonts cover Latin, Greek and Cyrillic. The Docker image also has a Korean
font (Nanum). For Japanese or Chinese text, or Korean on an install without the
image, add a CJK font on the server and Vaundro uses it for the characters the
bundled fonts lack:

```sh
apt-get install fonts-noto-cjk      # Japanese, Chinese and Korean
apt-get install fonts-nanum         # Korean only, smaller
```

Without one, those characters come out blank in the PDF, and the report page says
which characters are affected before you download it.

## Markdown

**Markdown** on a report downloads the same content as a `.md` file, for a wiki,
a doc or a pull request. Quotes are blockquotes, and each source number links to
the passage in Vaundro.

## Copy with source

Every highlight card, and every quote in a report, has **Copy with source**. It
puts three lines on the clipboard: the quote, who said it in which interview (and
when, if the interview has a date and the quote a time), and a link to the
passage:

```text
“Setup took three weeks because nobody owned the import.”
— Mina Park, Onboarding call, 3 Nov 2026, 12:34
https://app.vaundro.com/p/…/t/…?at=0-55#found
```

## Editing together

Several people can have the same report open and edit it at the same time.
Each section (title, summary, objectives, limitations, recommendations) and each
finding is saved on its own, so two people working on different parts never
overwrite each other.

When two people change the same part, the first save stands. The second person
gets the report back with both versions side by side, saved by whom and when,
and a box holding their own text to put the two together and save again.
Nothing they typed is lost. Under each section and finding the report shows who
changed it last and when, and [version history](#version-history) keeps every
earlier version.

This works through the edit forms (each carries a short fingerprint of what it
showed). The API saves without that check: the last save wins.

## Templates

A new report can start blank or from a template. Four are built in and offered
on every plan: interview study, usability test, discovery and win-loss. Each
fills in the objectives, limitations and recommendations with prompts and adds
a few finding headings to replace.

Editors can save any report as a template ("Save as a template" at the bottom
of the report). A template keeps the sections and the finding headings and
notes, never the quotes. It can be offered in this project or in every project
of the workspace; a template saved from a private project stays in that
project. Templates are listed, and can be deleted, at the bottom of a project's
Reports page. On the hosted service your own templates are a Team and Business
feature.

## Sharing outside the workspace

A link lets someone without an account read one report: a client, a board, an
agency. On the hosted service this is a Team and Business feature.

- **Off by default.** A workspace owner turns it on in the workspace settings
  (Sharing reports outside the workspace). Turning it off stops every working
  link at once, and turning it on again doesn't bring them back.
- **Making a link.** On the report, Share. Only editors who can see the project
  can make one, so a report in a private project can only be shared by someone
  on that project. A link can have a label (only the team sees it), a password
  (at least 8 characters; send it separately), and an end date (1, 7, 30 or 90
  days, or only when revoked). The link is shown once; the server keeps only a
  hash of it.
- **What a reader sees.** The report as it is when they open it: findings,
  quotes, sections and sources. No links back into the workspace, no
  interviews, recordings or comments. Participants show as "Participant 1" and
  interviews as "Interview S1" unless the editor ticked "Show participants'
  names". The page tells search engines not to index it and sends no referrer.
- **Passwords.** After 10 wrong tries the link refuses passwords for 15
  minutes. A right password is remembered in that browser for 12 hours.
- **Revoking.** Any editor can revoke a link on the report's Share page, and
  an owner can revoke any link from the workspace settings, also while the
  workspace is read-only. A revoked or expired link shows "This report isn't
  available" and never works again. Deleting the report stops its links too.
- **Every view logged.** The Share page lists each view with the time, the
  link and a short code for the browser (a keyed hash of the network address
  and browser, so repeat visits can be told apart; the address itself isn't
  kept). Making, revoking and the switch are in the activity log.
- **Plan changes.** When a hosted workspace moves to a plan without sharing,
  its links stop and the owners are emailed, as the downgrade rules in
  [hosted.md](hosted.md) describe. The reports are not touched.

Links and the view log are not in the workspace export: a link is a secret
that belongs to this server.

## Branding and approval

On the hosted service both are Business features. An owner sets them in the
workspace settings.

- **Branding.** A logo (PNG or SVG, up to 200 KB), a colour and a footer line
  (up to 200 characters). The logo sits at the top of the PDF and the shared
  page, the colour is used for headings and rules there, and the footer line
  is printed on every PDF page, under the title in Markdown downloads and at
  the bottom of shared pages. Pages inside Vaundro keep their usual look. The
  colour has to be dark enough to read on white (contrast 4.5:1). An SVG with
  scripts, event handlers, outside links or embedded HTML is refused rather
  than cleaned. The logo is stored in the database, not in the export; set it
  again after moving to another server.
- **Approval before publishing.** When an owner turns it on and names at least
  one reviewer (any member), a report needs one reviewer's approval before an
  editor can mark it published or make a share link. Its share links, old ones
  included, open only while it is approved; readers see "This report is being
  updated" in between. Any change to an approved report (text, findings,
  quotes) sends it back to review; saving without a change doesn't. Reviewers
  can withdraw an approval. Approving, withdrawing and being sent back show in
  the report's version history and the activity log. A report already marked
  published stays marked; only its links wait for the new approval.
- **Plan changes.** If a hosted workspace leaves Business, branding is no
  longer drawn and approval is no longer required. The settings are kept for
  when it comes back.

## Version history

Every report keeps its earlier versions: who changed it, when and what, with a way
to bring an old version back. See [recycle-bin.md](recycle-bin.md#version-history).
A deleted report stays in the recycle bin for 30 days.

## In the export

The workspace export (`project.json` in each project folder) includes every
report with its text, findings and quotes, and `workspace.json` holds the
workspace's own report templates.

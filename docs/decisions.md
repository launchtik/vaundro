# Decision notes

A decision note keeps a product decision next to the research behind it: the
question you were answering, what you decided, why, the quotes that support it,
the quotes that cut against it, and the reports it rests on. Months later,
anyone who asks "why did we do this?" can open the note and read the evidence.

Open a project and choose **Decisions**. Editors can write, change and delete
notes. Viewers can read them.

## What a note holds

- **Research question, what was decided, why**: plain text you write.
- **Status**: Proposed, Decided or Revisited. Marking a note Decided fills in
  today's date and your name if they are empty; you can change both under
  **Edit the note**.
- **Evidence for** and **Evidence against**: highlights you pick from the
  project. A quote can move from one side to the other.
- **Based on**: reports or single findings from the project's reports.
- **Interviews**: worked out from the evidence, one entry per interview.
- **History**: when the note was written and each change of status or owner,
  with who made it. Earlier versions of the text, evidence and linked reports are
  under **Earlier versions** ([recycle-bin.md](recycle-bin.md#version-history)).

Each side of the evidence shows the same count as the rest of the app, for
example *3 highlights · 3 interviews · 2 participants*, so one talkative
participant can't pass for many.

## When evidence goes away

When you add a highlight, its words, interview title, participant and date are
copied into the note. If the highlight is later deleted, the note keeps the
quote, marks it as removed and leaves it out of the counts. If a linked report or
finding is deleted, the note keeps its title and marks it removed. Deleting a note
never deletes highlights or reports.

A report that a note is based on lists the note under **Decisions based on this
report**.

## Tracking

These parts are on every self-hosted install, and on the Team and Business plans
of the hosted service:

- **Owner**: a workspace member who can see the project and follows the
  decision up. They see it in their [inbox](comments.md#the-inbox).
- **Implemented** status, for a decision that has been carried out.
- **New evidence**: highlights added to the project after the decision (or after
  the last time someone pressed **Mark all as checked**) that share a tag with
  the note's evidence. You can add them to either side from the note. The list of
  decisions shows how many each note has. Notes whose evidence has no tags have
  nothing to match on.

On the Starter plan, notes keep everything above except these three, and
anything set while the workspace had a bigger plan stays as it was.

## Weighing the evidence with AI

With an AI provider set up, an editor can press **Weigh the evidence with AI** on a
note. Vaundro reads the note's project (the note's own evidence first) and returns
quotes for and against the decision, each marked as said outright or inferred,
pairs of quotes that contradict each other, and how many interviews fall on each
side, including interviews read in full that never discussed it. These are counts
of interviews, not a survey: they never show how common a view is. Every quote is
checked against the text; a contradiction is shown only when both of its quotes
are found. Quotes the check reads differently from the note are pointed out, and
new ones can be added to the note from the check. Checks stay when the note is
deleted. On the hosted service, Team and Business.

## Export

The workspace export (`project.json`, under `decisions`) holds each note's text,
status, dates, owner, evidence (with a `removed` flag), the reports it is based
on and its history.

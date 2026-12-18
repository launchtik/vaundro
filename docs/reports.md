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

## Sharing outside the workspace

There is none yet. A report is visible to the people who can see its project,
and the PDF goes wherever you send it.

Links for people outside the workspace are planned as a Team and Business
feature: off by default, with optional passwords, expiry dates and every view
logged. When a hosted workspace moves to a plan without it, its outside links
will be switched off and the owner told, as the downgrade rules in
[hosted.md](hosted.md) describe.

## Version history

Every report keeps its earlier versions: who changed it, when and what, with a way
to bring an old version back. See [recycle-bin.md](recycle-bin.md#version-history).
A deleted report stays in the recycle bin for 30 days.

## In the export

The workspace export (`project.json` in each project folder) includes every
report with its text, findings and quotes.

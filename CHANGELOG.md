# Changelog

What changed in each Vaundro release, newest first. Upgrading is described in
the README under [Upgrading](README.md#upgrading); migrations run on start.

## Unreleased

## 0.1.0 (not yet released)

The first public release.

### Interviews

- Workspaces and projects, one project per study.
- Upload one or many transcripts (`.vtt`, `.srt`, `.docx`, `.txt`, `.md`,
  `.json`, `.csv`) or paste text. Exports from Zoom, Teams, Google Meet,
  Otter, Fireflies, Grain, Granola and Dovetail keep speakers, timestamps,
  and the call's title and date when the file has them.
- Highlights on any passage, with tags and notes; workspace and project tags
  with colours and counts.
- Search across transcripts and highlights, with phrases, exclusions and `or`.
- Dovetail import from its transcripts and highlights CSV, with column
  mapping and no duplicates on a second run.
- Optional transcription of audio and video on your own server (Whisper turbo
  or Parakeet, on the CPU), with speakers, marks on words to check, and a page
  to correct lines and rename speakers. The recording is deleted once the
  transcript is made. A quality check on reference recordings runs in CI.

### AI and Claude

- Themes, interview summaries and answers with cited quotes, on your own
  Anthropic key. Every quote is checked against the transcript.
- A read-only MCP server so Claude and other assistants can search and quote
  your interviews.

### Accounts and data

- Email and password accounts, owner / editor / viewer roles, invite links,
  API tokens.
- Activity log and a log of who opened each transcript.
- Export a whole workspace as a zip; delete a workspace or your own account.
- Idle sign-out.

### Running it

- Docker Compose setup; migrations run on start.
- Public demo mode (`DEMO_MODE=true`).
- Hosted plans and Polar billing code, off unless `HOSTED=true`.

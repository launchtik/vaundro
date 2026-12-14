# Call recorder and note-taker exports

What each tool lets people download, how Vaundro reads it, and how sure we are.
Checked against each tool's public help pages on 13 Dec 2026. "Unverified" means
the parser and its test were built from the docs, not from a real export: when
someone sends a real file, add it to `tests/test_recorders.py` and fix the parser.

| Tool | What it exports | How Vaundro reads it | Verified? |
|---|---|---|---|
| Zoom | Cloud recording transcript `.vtt` with "Name: text" cues | `vtt.py` | Covered since v0.1; layout not re-checked against a new export |
| Microsoft Teams | `.vtt` (`<v Name>` voice tags) and `.docx` ("Name   0:03" headers); older files and Stream use unpadded cue times (`0:0:0.0 --> 0:0:5.270`) with the name on its own line | `vtt.py` (cue layout, also inside `.docx`), `transcripts.py` (headers); "X started/stopped transcription" lines dropped | Unpadded times are documented; the `.docx` layouts come from other open-source importers |
| Teams, copied from the meeting | "Name / 0 minutes 29 seconds0:29 / Name 0 minutes 29 seconds / text / initials" | `transcripts._teams_copy_paste` | Unverified (described by another open-source importer) |
| Google Meet | A Google Doc in the organizer's Drive ("Title (date) - Transcript", Attendees, Transcript, "00:00:00", "Name: text"); download as `.docx` or `.txt` | `transcripts.py`; title and date from the first line | Doc layout unverified; Google's page doesn't show it |
| Otter | `.txt`, `.docx`, `.srt`, `.pdf` ("Name  0:03" headers) | `transcripts.py`, `vtt.py` | Covered since v0.1 |
| Fireflies | `.pdf`, `.docx`, `.srt`, `.csv`, `.json`, `.md` | `structured.py` for JSON/CSV, `transcripts.py` for MD/DOCX, `vtt.py` for SRT | **Unverified.** Fireflies doesn't document the files. JSON follows its API schema (`title`, `date`, `sentences[]` with `speaker_name`, `text`, `start_time`/`end_time` in seconds); CSV column names are guesses |
| Grain | `.md` ("Best for AI": title, date, length, link, participants, earlier action items, then the transcript), `.docx`, `.pdf`, `.srt`, `.vtt`; bulk export is a zip of `.md` files | `transcripts.py`: front matter, `**bold**` names and links are read, everything above a "Transcript" heading becomes title/date | **Unverified.** Grain's page doesn't show the transcript lines |
| Granola | Transcript copied or downloaded as text or `.docx` with `[00:00:00] Name: text` lines | `transcripts.py` (the same layout as the Google Meet Doc) | **Unverified.** No Granola-specific test or real file |
| Fathom | No file; "Copy Transcript" to the clipboard | Paste box | Copied layout ("0:00 - Name") covered since v0.1 |
| tl;dv | No file; copies the transcript as text | Paste box | Copied layout unverified |
| Tactiq | `.txt` and `.pdf` with meeting details, speakers, highlights, then the transcript | `transcripts.py` (the "Transcript" heading split) | Unverified |

Not built, on purpose:

- **API or OAuth connections** (Fireflies, Grain, Fathom, tl;dv, Zoom all have
  APIs). Every one needs an app registration, stored tokens per workspace, and
  sometimes a review by the vendor. File upload covers the switch-over case.
- **PDF** transcripts. Every tool that offers PDF also offers a text format.

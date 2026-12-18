# Imports and moving to Vaundro

Transcripts come in as files, as pasted text, or as recordings that Vaundro
[transcribes on your server](transcription.md). Highlights and tags can come from
Dovetail's highlights CSV.

## Transcript files

On a project page, use **Upload** with one or many files at once (up to 5 MB each):

| Format | Read as |
|---|---|
| `.vtt`, `.srt` | Subtitles with timestamps and speaker names |
| `.docx`, `.txt`, `.md` | Text; "Name: text" lines and "Name  0:03" headers become speakers |
| `.json`, `.csv` | Structured transcripts, such as Fireflies' export |

Speakers, timestamps, the title and the date are kept when the file has them. You can also
paste a transcript into the text box; Vaundro recognises the same layouts in pasted text.

### Duplicates and the preview

A file whose text is the same as an interview already in the project (spacing and capital
letters don't count), or as another file in the same upload, is held back. The upload stops on
a preview page that lists every file with its speakers, length and any warning; duplicates are
unticked, with **Add anyway** next to them, so a copy is only ever added on purpose. Pasting
text that is already there stops on the same page. Tick **Show me the files before adding
them** to see the preview for any upload. A file with the same name as an interview but
different text is added, with a note. Files waiting on a preview are kept for a day at most.

### The report and undo

Every upload and every Dovetail import is kept as one import, listed under **Past imports**
(`/p/{project}/imports`). Its page says what was added, what was skipped as a duplicate (with
a link to the interview it duplicates), and why each failed file or row failed.

**Undo import** takes out everything that import added: its interviews, with any highlights
made on them since, its highlights, and the tags it made that nothing else uses. They go to
the [recycle bin](recycle-bin.md), so each one can still be restored on its own. Comments on
them go with them. Version history isn't touched: an undone interview's history comes back
with it if it's restored. Editors and above can undo.

## From a call recorder or note-taker

| Tool | What to bring | How sure we are |
|---|---|---|
| Zoom | The cloud recording's `.vtt` transcript | Works |
| Microsoft Teams | `.vtt` download | Works |
| Microsoft Teams | `.docx` download, or text copied from the meeting | Experimental |
| Google Meet | The transcript Doc, downloaded as `.docx` or `.txt` | Experimental |
| Otter | `.txt`, `.docx` or `.srt` | Works |
| Fathom | **Copy Transcript**, then paste | Works |
| Fireflies | `.json`, `.csv`, `.md`, `.docx` or `.srt` | Experimental |
| Grain | `.md`, `.docx`, `.srt` or `.vtt` | Experimental |
| Granola | `.docx` or copied text with `[00:00:00] Name: text` lines | Experimental |
| tl;dv | Copied transcript, pasted | Experimental |
| Tactiq | `.txt` download | Experimental |

"Experimental" means the reader was built from the tool's documentation, not from a real
export. If one of these files comes out wrong, please send us a sample with the private parts
removed (hello@vaundro.com), and we'll fix the reader. Details for each tool are in
[recorder-formats.md](recorder-formats.md). Vaundro doesn't connect to these tools' accounts;
you download the file and upload it.

## From Dovetail

Dovetail has no full export, but each project can export its transcripts as `.vtt` files and
its highlights as a CSV.

1. In Vaundro, create a project and upload the `.vtt` files.
2. On the project page, use **Import from Dovetail** with the highlights CSV. Leave
   **Preview first** on to see what will happen before anything is saved, then press
   **Import** on the preview page.
3. If the preview can't find the highlight text column, type the column names from your file
   into the mapping fields and try again.

A highlight is placed on its passage when the CSV row names the transcript (by its title or
file name), or when its quote appears in exactly one transcript. Others are kept as unlinked
highlights with their source noted, and the preview says why each one couldn't be placed (no
interview with that name, quote not found, or found in several). Where the CSV names an
interview differently, **Match sources to interviews** on the preview lets you choose the
interview for each name; press **Preview again** to check. A start time (and end time) column
is read when the transcript itself has no times for the quote.

Importing the same file again doesn't make duplicates: rows imported before, rows repeated in
the file and quotes already highlighted at the same place are listed and skipped. Tick
**Include highlights already here** to add them again on purpose.

The CSV reader is **experimental**: its column names come from Dovetail's documentation and
haven't been checked against a real export yet. Use the preview, and tell us if a column
isn't found.

## In the API

- `POST /api/v1/projects/{project_id}/transcripts/upload-batch`: one import. Duplicates come
  back with `skipped: true`, `duplicate_of` and the reason in `error`; send `duplicates=allow`
  to add them anyway, or `dry_run=true` to check files without saving. Each result has
  `batch_id`, `speakers` and `length_ms`.
- `POST .../transcripts/upload` and `POST .../transcripts` (paste) answer **409** for text
  that is already in the project; send `allow_duplicate=true` to add it anyway.
- `POST .../imports/dovetail-csv`: the report adds `duplicates`, `unmatched` (with a reason
  each), `sources`, `times_kept` and `batch_id`. Optional `allow_duplicates=true` and
  `source_map` (JSON: source name in the CSV to interview id).
- `GET .../imports`, `GET .../imports/{batch_id}` and `POST .../imports/{batch_id}/undo`.

## Recordings

Upload an audio or video file and Vaundro makes the transcript on your own server, with
speakers. It's off until you turn it on: see [transcription.md](transcription.md).

## Moving between Vaundro servers

An owner can export a workspace as a zip and import it into an empty workspace on another
Vaundro server, hosted or self-hosted: see [export-import.md](export-import.md). To move a whole
server, [back up and restore](backups.md) the database instead.

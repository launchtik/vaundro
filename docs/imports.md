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
highlights with their source noted. Importing the same file again doesn't make duplicates.

The CSV reader is **experimental**: its column names come from Dovetail's documentation and
haven't been checked against a real export yet. Use the preview, and tell us if a column
isn't found.

The same import is in the API: `POST /api/v1/projects/{project_id}/imports/dovetail-csv`.

## Recordings

Upload an audio or video file and Vaundro makes the transcript on your own server, with
speakers. It's off until you turn it on: see [transcription.md](transcription.md).

## Moving between Vaundro servers

An owner can export a workspace as a zip and import it into an empty workspace on another
Vaundro server, hosted or self-hosted: see [export-import.md](export-import.md). To move a whole
server, [back up and restore](backups.md) the database instead.

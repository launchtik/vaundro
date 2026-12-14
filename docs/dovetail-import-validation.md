# Dovetail import: validation record

**Status: checked against synthetic exports only. Real-world validation is pending.**

No real Dovetail export has been available. Everything below was run against files that
`tests/dovetail_synth.py` generates to look like an export: transcripts as `.vtt` with `<v Speaker>` cues,
and a highlights CSV. The column names in those files are the ones the importer already accepts
(`HEADER_ALIASES` in `app/importers/dovetail_csv.py`); they are guesses, so these tests show that the importer
does what it was built to do, not that it reads what Dovetail really exports.

Last run: 14 December 2026, on a cloud test machine with Postgres 16.

## How to run it

```
pytest tests/test_dovetail_validation.py                               # small sizes, part of every run
VAUNDRO_IMPORT_SCALE=large pytest tests/test_dovetail_validation.py -s # the sizes reported below
```

## The synthetic export

| | Large run | Every-run size |
|---|---|---|
| Interviews (`.vtt`) | 100, 45 minutes each, about 180 cues and 31 KB each | 6, 8 minutes each |
| Highlights CSV rows | 3,300 (0.76 MB): 30 per interview plus 300 whose transcript is missing | 53 |
| Columns | Highlight, Title, Tags, Note (the transcript's name), Description, Participant, Highlight ID, URL, Created, plus two the importer doesn't use (Sentiment, Workspace) | same |

The text mixes English, Italian, French, German, Korean, Japanese and Arabic lines, emoji, curly quotes and
dashes. Tags include Korean, French and German names. Some quotes are a whole turn, some only its first
sentence, and some have doubled spaces and straight quotes where the transcript has curly ones. Some rows name
the transcript as `name.vtt`, others as `name`.

## Results

| Check | Result |
|---|---|
| Transcript alignment: every cue's text sits at its segment's offset, with its speaker and start time | Pass |
| Highlight positioning: each placed highlight's offsets point at exactly its text in the transcript, the text matches the row apart from spacing and quote marks, and its time is the start of its cue | Pass (3,000 of 3,000 placed; the 300 with a missing transcript kept unlinked) |
| Tags, including non-Latin names | Pass: every row's tags come through, nothing extra |
| Unicode and multilingual text | Pass |
| Missing columns: only the quote and an id | Pass: quotes are still placed when each appears in one transcript |
| Extra columns | Pass: listed as "Ignored columns", not an error |
| Unknown column names | Pass: a clear error that lists the columns found and the accepted names; a hand mapping then imports everything |
| Duplicates inside one file | Pass: skipped and counted |
| The same file imported again | Pass: nothing added, every row counted as already imported |
| A later export with one new row | Pass: only the new row is added |
| Re-import of a file with no id column | Pass: rows are recognised by transcript name and quote |
| Semicolon-separated, UTF-8 with BOM, UTF-16, Windows line endings | Pass: same rows as the plain file |
| Not UTF-8, empty file, header only | Pass: clear error or zero rows, nothing saved |
| Partly malformed file: rows with too few or too many cells, an unclosed quote at the end | **Fixed in this change.** Before, such rows were imported with their cells in the wrong columns (a one-cell line became a highlight). Now each is skipped and listed with its row number; the intact rows import |
| Preview accuracy | Pass: the preview's counts equal the real import's, through the API and the web page, and the preview saves nothing |
| Interrupted import (the database connection drops halfway) | Pass: the import is one transaction, so nothing is half-saved, no tags are left behind, and running it again imports everything |
| Speed, 3,300 rows with a transcript column | Preview 0.9 to 1.5 s, import about 2 s |
| Speed, 3,300 rows **without** a transcript column (each quote looked for in all 100 transcripts) | **Fixed in this change.** Before: still running after 10 minutes, because each transcript was re-normalised for every quote. Now 15 to 18 s across two runs |

## Limitations that remain

- **Real Dovetail files have not been tried.** Column names, how Dovetail separates several tags in one cell,
  what its "Note" column holds, its date format and its `.vtt` speaker markup are all unverified. Real-world
  validation stays pending until someone with a Dovetail account exports a project.
- Without a transcript column, a quote that appears in two transcripts is kept unlinked rather than guessed.
- Without a transcript column a large file is slow (15 to 18 s for 3,300 rows across 100 transcripts) and grows
  with rows × transcripts. Files are capped at 20 MB.
- Row numbers in the report count data rows. A blank line in the file is not counted, so after a blank line
  the number can be one lower than the spreadsheet's row.
- A quote whose words differ from the transcript (edited in Dovetail after it was highlighted) is kept
  unlinked, with its source noted.
- Highlight times come from the cue the quote starts in, so a quote that starts mid-cue gets the cue's start time.

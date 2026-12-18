# Call recorder and note-taker exports

The fixtures in [tests/fixtures/recorders](../tests/fixtures/recorders/) use made-up interview text.
**Unverified** means a layout still needs checking against a real export. Vendor documentation
often lists the file types without showing the contents, so some layouts and column names are inferred.

| Tool | What to bring and how Vaundro reads it | Real export status and sources |
|---|---|---|
| Zoom | Upload the cloud recording transcript `.vtt`. Speaker labels such as `Name: text` and cue start and end times are kept. | **Unverified.** [Zoom cloud recording transcripts](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0064927) |
| Microsoft Teams | Upload `.vtt` or `.docx`, or paste the transcript from the meeting. Supports voice tags, unpadded cue times, speaker headers and the copied layout with spoken times. | **Unverified.** DOCX and copied layouts come from descriptions by other importers. |
| Google Meet | Open the transcript in Google Docs and download it as `.docx` or `.txt`. The transcript section's speaker names and time markers are kept. Where a time marker covers a block, it is attached to the first turn of that block. | **Unverified.** Google's help describes the Docs export. [Google Meet transcripts](https://support.google.com/meet/answer/12849897?hl=en) |
| Otter | Upload `.txt`, `.docx` or `.srt`. Enable **Show speaker names** and **Show timestamps** when those options are available. | **Unverified.** [Otter export options](https://help.otter.ai/hc/en-us/articles/360047733634-Export-conversations) |
| Fireflies | Upload `.json`, `.csv`, `.md`, `.docx` or `.srt`. Include speaker labels and timestamps. JSON supports the documented sentence fields, including second-based times and names resolved from the speaker list. | **Unverified.** CSV headers and text layouts are inferred. [Fireflies downloads](https://guide.fireflies.ai/articles/3319752033-how-to-download-transcripts-summaries-and-meeting-recordings), [sentence schema](https://docs.fireflies.ai/schema/sentence) |
| Grain | Upload the AI-optimized `.md` transcript or a standard `.md`, `.docx`, `.srt` or `.vtt`. In the AI Markdown, Vaundro reads the **Full transcript** section and uses the preceding title and date. Unzip a bulk download before uploading the Markdown files. | **Unverified.** [Grain downloads](https://support.grain.com/en/articles/15297887-export-meetings), [AI transcript layout](https://support.grain.com/en/articles/14603999-ai-transcript-actions) |
| Granola | Paste copied text or upload a `.docx` with `[00:00:00] Name: text` lines. | **Unverified.** Uses the shared timestamped text parser. |
| Fathom | Use **Copy Transcript** and paste, or save the copied text as a `.txt` file and upload it. A saved JSON transcript response also works. | **Unverified.** [Fathom's JSON transcript schema](https://developers.fathom.ai/api-reference/recordings/get-transcript) |
| tl;dv | Use **Copy transcript** and paste, or save the copied text as a `.txt` file and upload it. | **Unverified.** [tl;dv copy instructions](https://support.tldv.io/en/articles/6122489-copy-or-download-a-transcript) |
| Tactiq | Upload `.txt`. Vaundro reads the section after the transcript heading when it recognizes that layout. | **Unverified.** |
| Dovetail | Upload transcript `.vtt` files first, then use **Import from Dovetail** with the project's highlights CSV. Inspect the preview and map any unrecognized columns. | **Unverified.** The vendor's docs confirm the downloads. Real highlights CSV headers still need checking. [Dovetail export instructions](https://docs.dovetail.com/help/projects/download-project-data), [validation record](dovetail-import-validation.md) |

Not built, on purpose:

- **API or OAuth connections** (Fireflies, Grain, Fathom, tl;dv, Zoom all have
  APIs). Every one needs an app registration, stored tokens per workspace, and
  sometimes a review by the vendor. File upload covers the switch-over case.
- **PDF** transcripts. Every tool that offers PDF also offers a text format.

# Fonts for PDF reports

Used by `app/report_pdf.py`. Bundled so a PDF looks the same on every install.

| File | From | Licence |
| --- | --- | --- |
| `Literata-Regular.ttf`, `Literata-SemiBold.ttf`, `Literata-Italic.ttf` | Literata (TypeTogether, Google Fonts), static instances of the variable font | SIL OFL 1.1, `OFL-Literata.txt` |
| `IBMPlexMono-Regular.ttf`, `IBMPlexMono-Medium.ttf`, `IBMPlexMono-Bold.ttf` | IBM Plex Mono | SIL OFL 1.1, `OFL-IBMPlexMono.txt` |

All six are subset with fontTools to Latin, Latin Extended, Greek, Cyrillic and
common punctuation to keep the image small. Characters outside that set fall back
to a CJK system font when one is installed (see `docs/reports.md`).

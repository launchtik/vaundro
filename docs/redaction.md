# Redacting sensitive details

Before an interview is shared or quoted, an editor can take out personal and payment details: open the
interview and choose **Redact** next to its heading (`/p/<project>/t/<interview>/redact`).

**This is a careful reader's helper, not anonymization.** Vaundro looks for common shapes of details and shows
what it found. It misses things (a name nobody said out loud, an address spelled out in words, a detail that
identifies someone on its own, like "the only nurse on the night shift") and it flags some things that are fine.
People can often be recognised from what they say even when every name is gone. Read the interview yourself
before you share it.

## What it looks for

| Kind | Examples | Becomes |
|---|---|---|
| Email addresses | jane.doe@example.com | `[email]` |
| Phone numbers | +44 20 7946 0958, (415) 555-0134, 415-555-0134, a number right after "call me" or "my mobile" | `[phone]` |
| Street addresses and postcodes | 221 Baker Street, 12 Oak Ave, Apt 4, Springfield, IL 62704; NW1 6XU | `[address]` |
| Names | the interview's participant and speaker labels, names people give ("my name is ..."), names after Mr, Ms, Dr | `[name 1]`, `[name 2]` ... |
| Card, bank, account and ID numbers | card numbers that pass the Luhn check, IBANs that pass their check digits, numbers said after "account number", "sort code" and similar, US social security numbers | `[card number]`, `[bank account]`, `[account number]`, `[ID number]` |
| Your own terms | a company, a product, a place, a nickname | `[redacted]` |

Names are numbered in the order they first appear, so readers can still tell people apart. A full name also
finds its first and last name said alone. Dates, prices and years are left alone.

## Preview, then confirm

Opening the page changes nothing. It lists each detail found once, with how many places it appears in and a few
of them in context. Everything found is ticked; untick what should stay. **Redact ticked details** asks once more,
then replaces every ticked detail everywhere it appears in the interview.

If someone changes the interview between your look and your confirmation, nothing is redacted and the page asks
you to check the list again. Only details the page found can be redacted, so the API can't be used to rewrite
other words.

## So the words don't linger

Redacting only the interview's text would leave the same words in its copies, so in the same step they are also
replaced in:

- the interview's title, participant, timed lines and highlights. Highlights keep pointing at the same words;
  one over a redacted detail now covers its label;
- **every saved version in the interview's history**, so restoring an older version can't bring the words back.
  The new version is marked "Sensitive details redacted";
- quotes copied into reports and decision notes from this interview, and their saved versions;
- AI themes, summaries and answers in the project (citations still open the right place), questions across
  projects and evidence checks;
- AI tag suggestions on this interview: ones still waiting are dropped (ask again for new ones), decided ones keep
  their place without the words;
- this interview's highlights waiting in the recycle bin;
- webhook messages still stored for the workspace's delivery log.

**Search** reads these same rows, so the old words stop matching at once.

What is not changed, and the page says so:

- text people wrote themselves: highlight notes, comments, report and decision text. The page lists where the
  details appear so you can edit them;
- the recording your link points to (Vaundro keeps only the link);
- the activity and access logs, which keep an interview's title as it was and can't be edited by design;
- emails and webhook messages already sent, and backups (which age out on their own schedule);
- stored scheduled exports: the page counts those that include the interview, and an owner can delete them in
  the same step.

The activity log records that an interview was redacted, how many details of each kind and what else changed,
never the details themselves.

## Workspace rules

Owners can set **Redaction rules** (`/w/<workspace>/redaction`, also linked from the workspace's settings and
tags): which kinds are ticked to begin with, terms to look for in every interview (a client's name, say), and a
reminder at the top of any interview where something looks sensitive. Everyone in the workspace can read the
rules. Rules only start the Redact page; nothing is redacted without someone confirming.

## Plans

On app.vaundro.com, the built-in kinds are on every plan. Your own terms need Team or Business, and workspace
rules need Business. Rules saved on Business keep applying on the Redact page after a plan change; changing them
needs the plan again. A self-hosted server has everything.

## API

```
POST /api/v1/projects/{project}/transcripts/{interview}/redaction/preview
     {"kinds": ["email", "phone"], "terms": ["Acme"]}
POST /api/v1/projects/{project}/transcripts/{interview}/redaction
     {"kinds": [...], "terms": [...], "values": ["email:jane@example.com"], "fingerprint": "<from the preview>",
      "delete_scheduled_exports": false}
```

The preview changes nothing and returns each detail with a `key`, its places and the `fingerprint` of the
interview. Redacting needs an editor and a write token, sends back what changed, and answers 409 if the
interview changed since the preview.

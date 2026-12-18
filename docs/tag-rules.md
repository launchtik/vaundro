# Tagging rules

For tags proposed by AI and accepted by a person, see [Suggested tags](tag-suggestions.md).

A tagging rule puts a tag on a highlight because of its words: "too expensive", "price" or "costs too much" can
tag a highlight **Pricing**. Rules don't use AI, never remove a tag, and run on every new highlight, whatever adds
it (the page, the API, an import or a transcription). They come with the Team and Business plans and with every
self-hosted install.

Find them at **Tagging rules** under the workspace's tags (`/w/<workspace>/tag-rules`). Everyone in the workspace
can read the rules. Editors and owners add, change, turn off and delete them, and each change is in the activity
log.

## How matching works

- One phrase a line, up to 30 a rule and 100 characters a phrase.
- Case, curly quotes and extra spaces are ignored.
- Whole words only: `price` matches "the price is" but not "priceless". Write out other forms you want
  (`price`, `prices`, `pricing`).
- A rule for a workspace tag works in every project. A rule for a project's own tag only works in that project.

## New interviews

Tick **Also look through new interviews** and the rule reads each new interview too: every sentence with one of
its phrases becomes a highlight with the tag, up to 100 an interview. Speaker labels are left out of the
highlight. This is off by default.

## Preview and existing highlights

**Preview** shows how many existing highlights a rule would tag, with up to 10 examples, before you add it.
Nothing changes. Rules only touch new highlights until someone presses **Apply to existing highlights** on the
rule, which asks first and records how many highlights got the tag.

Each rule shows how many highlights it has tagged so far. Everyone in the workspace sees that number, so highlights
in private projects are not counted in it. A rule about a private project's own tag can only be seen and changed by
people who can see that project.

## Plans and exports

When a hosted plan stops including tagging rules, the rules are kept but stop running. They can still be turned
off or deleted, and the tags they added stay.

Tags that rules added are in a [workspace export](export-import.md); the rules themselves aren't, so make them
again on the new server. Importing an export doesn't run rules or send [webhooks](webhooks.md).

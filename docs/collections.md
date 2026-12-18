# Collections

A collection is a set of highlights the team keeps adding to, from any project in the workspace. Use one for a
question that outlives a single study, like "Why teams churn" or "Onboarding pain".

Collections come with the Team and Business plans on the hosted service, and with every self-hosted server.

## Making one and adding to it

- **From a highlight.** Open a highlight and use its **Add to collection** box. Pick an existing collection or type a
  new name: a new name makes the collection.
- **A whole tag at once.** Filter a project's highlights (or the workspace's highlights) by a tag, then use
  **Add all … to a collection**. Up to 500 highlights go in one step.
- **From Collections.** The sidebar's **Collections** page lists every collection and has a form to make one.

A highlight can be in any number of collections. Adding one that is already there does nothing.

## Who can do what

| | Viewer | Editor | Owner |
|---|---|---|---|
| Read collections | yes | yes | yes |
| Make, rename, add highlights | | yes | yes |
| Take highlights out, delete a collection | | yes | yes |

Highlights from a private project are only shown to the people who can see that project. Everyone else sees the
collection without them, and its counts leave them out too. Nobody can add a highlight from a project they can't see.

Deleting a collection never deletes its highlights. Deleting a highlight or its project takes it out of every
collection.

If the workspace's plan no longer includes collections, the ones you have stay readable, and you can still take
highlights out and delete them. Making new ones and adding to them wait for the plan.

## API

All under `/api/v1`, with a token for a member of the workspace (editor for changes).

- `GET /workspaces/{id}/collections` every collection, with counts of highlights, interviews and participants you can
  see.
- `POST /workspaces/{id}/collections` with `{"name": "...", "description": "..."}`.
- `GET /workspaces/{id}/collections/{collection_id}` the collection and the ids of its highlights you can see.
- `POST /workspaces/{id}/collections/{collection_id}/highlights` with `{"highlight_ids": [...]}`. Ids already in the
  collection are skipped. An id you can't see refuses the whole request.
- `DELETE /workspaces/{id}/collections/{collection_id}/highlights/{highlight_id}` and
  `DELETE /workspaces/{id}/collections/{collection_id}`.

## Export

Collections, with the highlights in them, are part of the workspace export and come back with an import
([export-import.md](export-import.md)).

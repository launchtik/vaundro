# Search by meaning

Word search finds the words you type. Search by meaning finds what people said in other words: "too
expensive" finds "the price put me off" and "I couldn't afford it". On the search page, choose
**Search by: Meaning**. Filters, grouping and saved searches work the same way in both.

Results come closest first. A highlight is listed for its own words and its research note; a passage of a
transcript is listed when no highlight already covers it. Write the search the way a participant might say
it, for example "setup took too long" rather than "onboarding friction".

## How it works

Each interview is cut into passages (a speaker's turn, or about 1,200 characters of a long one), and each
passage and each highlight (its words plus its note) is turned into a vector: a list of numbers that
places text with a similar meaning close together. A search turns your words into a vector the same way
and lists the passages and highlights closest to it.

- **The built-in model** is [bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) (MIT
  licence), run on the server's CPU with ONNX Runtime. Interview text never leaves the server. It is
  English; other languages match poorly. Why this model: [semantic-search.md](semantic-search.md).
- **The vectors** are kept in Postgres with [pgvector](https://github.com/pgvector/pgvector), in the
  tables `meaning_items` and `meaning_vectors`, next to the interviews they came from.
- **Background work**: new and changed interviews and highlights get vectors within a minute or so. A
  one-hour interview takes about 2 seconds of CPU. While a workspace is being prepared, the search page
  says how many interviews are ready, and searches those.
- **Edits**: when an interview's text changes (a correction or a redaction) or a highlight's words or
  note change, its old vectors are deleted at once and new ones are made. Deleting an interview deletes
  its vectors. Search never shows text that is no longer there.
- **Private projects** stay hidden from people who can't open them, in the same way as in word search.

The vectors are not in the workspace export or the recycle bin: they are made again from the interviews.

## The owner's setting

In the workspace's **AI settings**, an owner chooses how search by meaning works:

- **Built-in model** (the default): runs on the Vaundro server.
- **This workspace's own AI server**: an OpenAI-compatible `/embeddings` endpoint with the workspace's own
  AI settings and key (OpenAI, Azure OpenAI, Ollama, vLLM and others that speak the same API). Name the
  embeddings model, for example `text-embedding-3-small` on OpenAI or `nomic-embed-text` on Ollama.
  Every interview is sent to that server to be prepared, and each search sends the words searched.
  Anthropic has no embeddings API, so a workspace whose AI is Anthropic uses the built-in model.
- **Off**: deletes the workspace's vectors. Word search works as always.

When the model changes, the workspace is prepared again in the background; until then search by meaning
covers the interviews already done with the new model, and the old vectors are deleted once it has caught
up. If the workspace's own AI server fails, the search page says why and tries again after 15 minutes.

The API has the same setting at `GET` / `PUT /api/v1/workspaces/{id}/meaning-search`, and searches by
meaning with `by=meaning` on `GET /api/v1/workspaces/{id}/search` and `GET /api/v1/projects/{id}/search`
(`rank` is then the similarity, from -1 to 1).

## Running your own copy

Search by meaning needs two things on the server:

1. **pgvector in Postgres.** `docker-compose.yml` uses the `pgvector/pgvector:pg16` image, a drop-in
   replacement for the official `postgres:16` image with the same data. If you already run
   `postgres:16`, change the image name and start it again; nothing else changes. Railway's Postgres
   image includes pgvector. Database migration 0048 turns on the extension where it is available. If
   Postgres had no pgvector then, install it and run `vaundro meaning setup`.
2. **The built-in model**, in the `meaning` extra. The Docker image includes it and downloads the model
   (67 MB) when it is built; build with `--build-arg MEANING=false` to leave it out. Without Docker:
   `pip install '.[meaning]'` and `vaundro meaning download`. It needs about 300 MB of memory while
   loaded, from the first search by meaning or the first interview it prepares.

Without either, search by meaning stays off, says why on the search page, and word search works as
always.

| Setting | Default | What it does |
| --- | --- | --- |
| `MEANING_SEARCH` | `true` | Search by meaning on this server. `false` turns it off for every workspace |
| `MEANING_MODEL_DIR` | `/models/meaning` | Where the built-in model is kept |
| `MEANING_THREADS` | `2` | CPU threads for the built-in model |
| `MEANING_BACKGROUND` | `true` | Prepare interviews in the background. Leave it on; the tests turn it off |

Commands:

- `vaundro meaning status`: whether pgvector, the tables and the model are there, and how far each
  workspace is. `/healthz/meaning` shows the server part, with no workspace data.
- `vaundro meaning setup`: turns on pgvector and makes the tables, after pgvector was installed later.
- `vaundro meaning index`: prepares everything waiting now, instead of in the background.
- `vaundro meaning download`: fetches the built-in model.

The demo has no search by meaning.

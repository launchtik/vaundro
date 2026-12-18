# Search by meaning: model benchmark

The feature built from this is described in [search-by-meaning.md](search-by-meaning.md).

Master plan step 64. Before building search by meaning, small embedding models that can run on
Vaundro's own server were measured against the word search Vaundro has today. Nothing here is built
into the app yet; this page is the evidence for choosing a model.

Run it again with `scripts/semantic_bench.py` (how to run it is at the top of the file). On a pull
request that changes the script or its test set, the `semantic-bench` workflow runs it on GitHub
and shows the table on the check. That workflow gates nothing.

## The test

- **Answers searched:** 266 participant answers. 69 come from the example interviews in `examples/`
  and `tests/qc/tools/dialogues.json`. 197 come from 15 made-up interviews in `tests/qc/semantic/`
  about business software, consumer apps and services, written so that common words (price, export,
  notifications, support) appear across many interviews.
- **Searches:** 123, each with the answers a researcher would want back. 57 describe an answer in
  different words ("food left outside spoiling while the customer is at work"), 34 look for a theme
  ("workaround with spreadsheets"), 32 share words with the answer.
- **Scores:** recall@10 is the share of the wanted answers that appear in the first 10 results. MRR
  (mean reciprocal rank) is 1 when the first result is a wanted answer, 0.5 when it is the second, and
  so on, averaged.
- **Speed and memory:** each model runs in its own process with 2 CPU threads (the size of the Railway
  worker), through ONNX Runtime with no PyTorch. "Model memory" is the process's peak memory minus
  what it used before the model loaded. Measured on GitHub's test machine (Intel Xeon 6975P-C), 18
  December 2026. Railway's CPUs will differ somewhat.

## Results

| Method | Recall@10 | MRR | Different words | Theme | Same words | Words a second | One search | Model memory | Licence |
|---|---|---|---|---|---|---|---|---|---|
| Word search as today (every word must match) | 0.18 | 0.18 | 0.00 | 0.03 | 0.67 | | | | |
| Word search, any word may match | 0.63 | 0.56 | 0.46 | 0.57 | 1.00 | | | | |
| potion-base-8M (static) | 0.88 | 0.70 | 0.85 | 0.81 | 1.00 | 975,575 | 0.04 ms | 121 MB | MIT |
| potion-retrieval-32M (static) | 0.78 | 0.64 | 0.70 | 0.73 | 0.97 | 875,573 | 0.04 ms | 230 MB | MIT |
| WordLlama l2_supercat (static) | 0.80 | 0.62 | 0.77 | 0.65 | 1.00 | 621,935 | 0.04 ms | 90 MB | MIT |
| all-MiniLM-L6-v2 | 0.91 | 0.76 | 0.89 | 0.87 | 0.98 | 9,349 | 1.7 ms | 256 MB | Apache 2.0 |
| snowflake-arctic-embed-xs | 0.84 | 0.73 | 0.79 | 0.78 | 1.00 | 9,623 | 2.3 ms | 258 MB | Apache 2.0 |
| snowflake-arctic-embed-s | 0.90 | 0.78 | 0.90 | 0.80 | 1.00 | 4,861 | 6.0 ms | 324 MB | Apache 2.0 |
| **bge-small-en-v1.5** | **0.91** | **0.82** | **0.93** | 0.81 | 1.00 | 3,886 | 6.1 ms | 297 MB | MIT |
| granite-embedding-small-english-r2 | 0.86 | 0.74 | 0.77 | 0.89 | 1.00 | 3,685 | 6.3 ms | 434 MB | Apache 2.0 |
| jina-embeddings-v2-small-en | 0.92 | 0.80 | 0.92 | 0.84 | 1.00 | 6,475 | 2.4 ms | 313 MB | Apache 2.0 |
| nomic-embed-text-v1.5 (8-bit) | 0.94 | 0.81 | 0.90 | 0.94 | 0.98 | 2,849 | 7.5 ms | 577 MB | Apache 2.0 |
| embeddinggemma-300m | 0.97 | 0.91 | 0.96 | 0.96 | 1.00 | 1,132 | 26 ms | 1,400 MB | Gemma terms |

"Different words", "Theme" and "Same words" are recall@10 for each kind of search.

Mixing in word search: ranking a model's results together with the any-word search (reciprocal rank
fusion) made every model worse, for example bge-small fell to 0.83 recall@10 and 0.69 MRR, because
any-word search pulls in answers that share one common word. Mixing in the every-word search changed
little (bge-small the same, nomic and MiniLM slightly better), because it only adds the rare answers
that contain every word of the search.

## What it means

- Today's word search misses most searches written the way researchers think: it found no answer for
  any of the 57 searches in different words. Every model tested does far better.
- Among the small models, bge-small-en-v1.5, jina-v2-small, MiniLM and nomic are close on recall
  (0.91 to 0.94). bge-small puts the right answer first most often of the four (MRR 0.82).
- embeddinggemma-300m is clearly the best (0.97, MRR 0.91) but needs about 1.4 GB more memory, is
  3 to 15 times slower, and comes under Google's Gemma terms rather than an open-source licence.
- The static models (potion, WordLlama) are a thousand times faster and tiny, but miss more.

## Cost on Railway

At Railway's price of about $10 per GB of memory a month, keeping a model loaded in the web app costs
roughly its model memory: about $3 a month for bge-small, $1.20 for potion-base-8M and $14 for
embeddinggemma. Searches need the model loaded in the app, so it can't be unloaded between searches
the way the transcription model is.

Making the vectors is cheap: a one-hour interview is about 9,000 words, which bge-small embeds in
about 2.3 seconds of 2 CPU threads (embeddinggemma about 8 seconds). The CPU cost is far below a cent.

## Storing the vectors

Railway's Postgres image (railwayapp-templates/postgres-ssl, the Postgres 18 build) installs pgvector 0.8, so
`CREATE EXTENSION vector` works there; confirm on the production database with
`SELECT * FROM pg_available_extensions WHERE name = 'vector'` before building. A 384-number vector
stored as `halfvec` takes 768 bytes, so a one-hour interview (about 120 answers) adds about 0.1 MB
before the search index. An HNSW index keeps searches fast as workspaces grow. (As built, vectors are
stored as `vector` so a workspace's own model can have any size, and each search reads one workspace's
vectors in full, which takes milliseconds for thousands of interviews.)

Self-hosted installs used the official `postgres` image in `docker-compose.yml`, which has no pgvector;
it now uses the `pgvector/pgvector` image of the same Postgres version, a drop-in replacement. Without
pgvector, search by meaning stays off and word search works as before.

## A customer's own embeddings key

Vaundro's AI is bring-your-own-key, and the same can apply here as an option:

- Default: the built-in model on Vaundro's server. No text leaves the server.
- Option: an OpenAI-compatible `/v1/embeddings` endpoint with the workspace's own key (OpenAI, Azure
  OpenAI, Ollama, and others that speak the same API), using the URL and key fields the AI settings
  already have. Anthropic has no embeddings API, so a workspace that uses an Anthropic key for AI
  keeps the built-in model for search.
- Each stored vector records the model that made it. Changing the model re-embeds the workspace in
  the background. (As built, search covers only the vectors from the current model while that runs, because
  vectors from two models can't be compared; see [search-by-meaning.md](search-by-meaning.md).)
- With the option on, interview text is sent to that provider when it is added, the same way AI
  questions already send it. The settings page and the data page would say so.

## Recommendation

bge-small-en-v1.5 as the built-in model: top recall among the small models, the best first result,
about 300 MB of memory ($3 a month on Railway), 6 ms a search and an MIT licence. Search by meaning
ranks by the model; the every-word match can stay as an exact-words mode. The customer's own
embeddings key comes as an option, as above.

Limits of this test: the made-up interviews and their searches were written with AI help, the set is
small (266 answers) and English only, and a real workspace's answers may be longer. A non-English
workspace would need a multilingual model, which this test did not cover.

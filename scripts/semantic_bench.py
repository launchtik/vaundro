"""Benchmark small self-hosted embedding models for search by meaning (master plan step 64).

Measures, on interview-style text, how well each model finds the right answers, how fast it runs on 2 CPU
threads (the Railway worker's size), and how much memory it needs. Postgres full-text search (what Vaundro
uses today) is measured on the same questions as the baseline, plus a hybrid of both.

Test set: every participant answer in examples/ and tests/qc/tools/dialogues.json, plus the made-up interviews
in tests/qc/semantic/set_*.json (about 270 answers), and the 123 searches in tests/qc/semantic/*.json, each with
the answers a researcher would want back. See docs/semantic-search.md for the results and what they mean.

    pip install fastembed wordllama psutil
    DATABASE_URL=postgresql://... python scripts/semantic_bench.py --out bench.json      # all models
    python scripts/semantic_bench.py --models bge-small,potion-8m                         # a few, no Postgres

Models download from Hugging Face the first time (fastembed's cache, FASTEMBED_CACHE_PATH). Each model runs
in its own process so its peak memory can be read on its own.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

THREADS = 2
K = 10

BGE_Q = "Represent this sentence for searching relevant passages: "
# name -> (library, model id, query prefix, document prefix)
MODELS = {
    "potion-8m": ("fastembed", "minishlab/potion-base-8M", "", ""),
    "potion-retrieval-32m": ("fastembed", "minishlab/potion-retrieval-32M", "", ""),
    "wordllama": ("wordllama", "l2_supercat 256", "", ""),
    "minilm-l6": ("fastembed", "sentence-transformers/all-MiniLM-L6-v2", "", ""),
    "arctic-xs": ("fastembed", "snowflake/snowflake-arctic-embed-xs", BGE_Q, ""),
    "arctic-s": ("fastembed", "snowflake/snowflake-arctic-embed-s", BGE_Q, ""),
    "bge-small": ("fastembed", "BAAI/bge-small-en-v1.5", BGE_Q, ""),
    "granite-small-r2": ("fastembed", "ibm-granite/granite-embedding-small-english-r2", "", ""),
    "jina-v2-small": ("fastembed", "jinaai/jina-embeddings-v2-small-en", "", ""),
    "nomic-v1.5-q": ("fastembed", "nomic-ai/nomic-embed-text-v1.5-Q", "search_query: ", "search_document: "),
    "embeddinggemma-300m": ("fastembed", "google/embeddinggemma-300m",
                            "task: search result | query: ", "title: none | text: "),
}


# ---------------------------------------------------------------- test set

def load_testset() -> tuple[list[dict], list[dict]]:
    """Return (answers, queries). An answer is {"key": (interview, n), "text": ...}."""
    from app.importers.transcripts import parse_file

    answers: list[dict] = []
    files = sorted(glob.glob(str(ROOT / "examples/demo-workspace/*/*.vtt")))
    files += sorted(f for f in glob.glob(str(ROOT / "examples/sample-interviews/*"))
                    if not f.endswith(("README.md", ".csv")))
    for f in files:
        parsed = parse_file(os.path.basename(f), Path(f).read_bytes())
        said = [s["text"] for s in parsed.segments or []
                if s.get("speaker") and "interview" not in s["speaker"].lower()]
        stem = os.path.basename(f).split(".")[0]
        answers += [{"key": (stem, n), "text": t} for n, t in enumerate(said)]
    for d in json.loads((ROOT / "tests/qc/tools/dialogues.json").read_text()):
        said = [t for who, t in d["turns"] if who == "B"]
        answers += [{"key": (d["id"], n), "text": t} for n, t in enumerate(said)]

    queries: list[dict] = []
    for f in sorted(glob.glob(str(ROOT / "tests/qc/semantic/*.json"))):
        data = json.loads(Path(f).read_text())
        for iv in data.get("interviews", []):
            answers += [{"key": (iv["id"], n), "text": t} for n, t in enumerate(iv["turns"])]
        queries += data["queries"]

    keys = {a["key"] for a in answers}
    for q in queries:
        q["relevant"] = [tuple(r) for r in q["relevant"]]
        missing = [r for r in q["relevant"] if r not in keys]
        if missing:
            raise SystemExit(f"query {q['q']!r} points at answers that don't exist: {missing}")
    return answers, queries


# ---------------------------------------------------------------- scoring

def score(ranked: list[list[int]], answers: list[dict], queries: list[dict]) -> dict:
    """recall@5, recall@10, MRR@10 and nDCG@10, overall and by kind of search."""
    rows = []
    for q, order in zip(queries, ranked):
        rel = set(q["relevant"])
        top = [answers[i]["key"] for i in order[:K]]
        hits = [k in rel for k in top]
        first = next((n for n, h in enumerate(hits) if h), None)
        dcg = sum(1 / math.log2(n + 2) for n, h in enumerate(hits) if h)
        ideal = sum(1 / math.log2(n + 2) for n in range(min(len(rel), K)))
        rows.append({"kind": q["kind"], "r5": sum(hits[:5]) / len(rel), "r10": sum(hits) / len(rel),
                     "mrr": 0 if first is None else 1 / (first + 1), "ndcg": dcg / ideal,
                     "found_any": first is not None})

    def agg(rs):
        return {m: round(statistics.mean(r[m] for r in rs), 3) for m in ("r5", "r10", "mrr", "ndcg", "found_any")}

    out = {"all": agg(rows)}
    for kind in sorted({r["kind"] for r in rows}):
        out[kind] = agg([r for r in rows if r["kind"] == kind])
    return out


def rrf(*rankings: list[int], k: int = 60) -> list[int]:
    s: dict[int, float] = {}
    for r in rankings:
        for n, i in enumerate(r):
            s[i] = s.get(i, 0) + 1 / (k + n + 1)
    return sorted(s, key=lambda i: -s[i])


# ---------------------------------------------------------------- full-text baseline (what Vaundro does today)

def fts_rankings(answers: list[dict], queries: list[dict], url: str) -> dict[str, list[list[int]]]:
    import psycopg

    url = url.replace("postgresql+psycopg://", "postgresql://")
    out: dict[str, list[list[int]]] = {"fts-and": [], "fts-or": []}
    with psycopg.connect(url) as con:
        con.execute("CREATE TEMP TABLE a (id int, body text, search tsvector "
                    "GENERATED ALWAYS AS (to_tsvector('english', body)) STORED)")
        with con.cursor() as cur:
            cur.executemany("INSERT INTO a VALUES (%s, %s)", [(i, x["text"]) for i, x in enumerate(answers)])
        # As app/search_view.py: every word must match (websearch_to_tsquery), ranked by ts_rank.
        and_sql = ("SELECT id FROM a, websearch_to_tsquery('english', %s) q WHERE search @@ q "
                   "ORDER BY ts_rank(search, q) DESC, id LIMIT 50")
        # As app/ai/cross.py: any word may match.
        or_sql = ("SELECT id FROM a, CAST(replace(CAST(plainto_tsquery('english', %s) AS text), '&', '|') "
                  "AS tsquery) q WHERE search @@ q ORDER BY ts_rank(search, q) DESC, id LIMIT 50")
        for q in queries:
            out["fts-and"].append([r[0] for r in con.execute(and_sql, (q["q"],))])
            out["fts-or"].append([r[0] for r in con.execute(or_sql, (q["q"],))])
    return out


# ---------------------------------------------------------------- one model, in its own process

def run_model(name: str) -> dict:
    import numpy as np

    lib, model_id, qp, dp = MODELS[name]
    answers, queries = load_testset()
    docs = [dp + a["text"] for a in answers]
    qs = [qp + q["q"] for q in queries]
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    t = time.perf_counter()
    if lib == "wordllama":
        from wordllama import WordLlama

        wl = WordLlama.load(dim=256)
        embed = lambda texts: np.asarray(wl.embed(list(texts), norm=True), dtype=np.float32)  # noqa: E731
    else:
        from fastembed import TextEmbedding

        te = TextEmbedding(model_id, threads=THREADS)
        embed = lambda texts: np.asarray(list(te.embed(list(texts), batch_size=16)), dtype=np.float32)  # noqa: E731
    load_s = time.perf_counter() - t

    embed(docs[:4])  # warm up
    t = time.perf_counter()
    dv = embed(docs)
    index_s = time.perf_counter() - t
    words = sum(len(d.split()) for d in docs)

    lat = []
    for q in qs[:40]:
        t = time.perf_counter()
        embed([q])
        lat.append(time.perf_counter() - t)
    qv = embed(qs)

    dv /= np.linalg.norm(dv, axis=1, keepdims=True)
    qv /= np.linalg.norm(qv, axis=1, keepdims=True)
    ranked = [list(np.argsort(-row)[:50]) for row in qv @ dv.T]
    return {
        "name": name, "model": model_id, "dims": int(dv.shape[1]),
        "load_s": round(load_s, 2),
        "words_per_s": round(words / index_s),
        "query_ms_median": round(statistics.median(lat) * 1000, 2),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        "rss_before_model_mb": round(rss0 / 1024),
        "ranked": [[int(i) for i in r] for r in ranked],
    }


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=",".join(MODELS), help="comma-separated: " + ", ".join(MODELS))
    ap.add_argument("--out", default="semantic-bench.json")
    ap.add_argument("--one", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.one:  # child process
        os.environ.setdefault("OMP_NUM_THREADS", str(THREADS))
        print(json.dumps(run_model(args.one)))
        return

    answers, queries = load_testset()
    print(f"{len(answers)} answers, {len(queries)} searches "
          f"({', '.join(f'{k} {sum(q['kind'] == k for q in queries)}' for k in sorted({q['kind'] for q in queries}))})")
    results: dict = {"answers": len(answers), "queries": len(queries), "threads": THREADS, "methods": {}}
    fts = {}
    if os.environ.get("DATABASE_URL"):
        fts = fts_rankings(answers, queries, os.environ["DATABASE_URL"])
        for name, ranked in fts.items():
            results["methods"][name] = {"quality": score(ranked, answers, queries)}

    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        env = dict(os.environ, OMP_NUM_THREADS=str(THREADS))
        p = subprocess.run([sys.executable, __file__, "--one", name], capture_output=True, text=True, env=env)
        if p.returncode:
            print(f"{name}: failed\n{p.stderr[-1500:]}")
            results["methods"][name] = {"error": p.stderr[-500:]}
            continue
        r = json.loads(p.stdout.strip().splitlines()[-1])
        ranked = r.pop("ranked")
        r["quality"] = score(ranked, answers, queries)
        results["methods"][name] = r
        if fts:  # hybrids: with any-word search, and with all-words search (only boosts exact matches)
            results["methods"][name + " + any-word"] = {"quality": score(
                [rrf(v, f) for v, f in zip(ranked, fts["fts-or"])], answers, queries)}
            results["methods"][name + " + all-words"] = {"quality": score(
                [rrf(v, f) for v, f in zip(ranked, fts["fts-and"])], answers, queries)}

    Path(args.out).write_text(json.dumps(results, indent=1))
    print(f"\n{'method':28} {'recall@5':>8} {'recall@10':>9} {'MRR@10':>7} {'nDCG@10':>8} "
          f"{'paraphr.':>8} {'concept':>8} {'keyword':>8} {'words/s':>8} {'query ms':>8} {'load s':>7} {'peak MB':>8} {'model MB':>8}")
    for name, r in results["methods"].items():
        if "error" in r:
            print(f"{name:28} failed")
            continue
        q = r["quality"]
        print(f"{name:28} {q['all']['r5']:8.2f} {q['all']['r10']:9.2f} {q['all']['mrr']:7.2f} {q['all']['ndcg']:8.2f} "
              f"{q.get('paraphrase', {}).get('r10', 0):8.2f} {q.get('concept', {}).get('r10', 0):8.2f} "
              f"{q.get('keyword', {}).get('r10', 0):8.2f} {r.get('words_per_s', ''):>8} "
              f"{r.get('query_ms_median', ''):>8} {r.get('load_s', ''):>7} {r.get('peak_rss_mb', ''):>8} "
              f"{r['peak_rss_mb'] - r['rss_before_model_mb'] if 'peak_rss_mb' in r else '':>8}")


if __name__ == "__main__":
    main()

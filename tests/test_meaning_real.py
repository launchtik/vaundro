"""Search by meaning with the real built-in model, bge-small-en-v1.5, end to end: interviews in, vectors in
pgvector, the search page and meaning.find out. It downloads the model (67 MB) the first time, so it runs only
with VAUNDRO_MEANING_REAL=1 and the `meaning` extra installed (the tests workflow does both).

The quality check reuses the benchmark's test set (scripts/semantic_bench.py, docs/semantic-search.md): about
270 interview answers, each stored as an interview of its own, and its 123 searches. It also prints how the
similarity scores fall, which is what meaning.MIN_SCORE was set from."""
import os
import statistics
import sys
import uuid
from pathlib import Path

import pytest

if os.environ.get("VAUNDRO_MEANING_REAL") != "1":
    pytest.skip("set VAUNDRO_MEANING_REAL=1 to run the real search model", allow_module_level=True)
pytest.importorskip("fastembed")

from app import meaning  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from tests.helpers import make_project  # noqa: E402
from tests.test_meaning import GRACE, TOM, _index, _ws  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import semantic_bench as bench  # noqa: E402


@pytest.fixture(autouse=True)
def real_model():
    meaning.set_embedder_override(None)
    yield


def test_the_search_page_finds_other_words(client):
    ws, proj = make_project(client, "Real model")
    pid = proj["id"]
    client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Grace", "body": GRACE})
    client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Tom", "body": TOM})
    _index(ws["id"])
    page = client.get(f"/p/{pid}/search", params={"q": "too expensive", "by": "meaning"}).text
    assert "the price put me off" in page and "afford it once my hours were cut" in page
    assert "recipes were lovely" not in page
    page = client.get(f"/p/{pid}/search", params={"q": "the app was slow", "by": "meaning"}).text
    assert "sluggish on my old phone" in page


def _ranked(db, w, queries, by_tid):
    ranked, scores = [], []
    for q in queries:
        found = meaning.find(db, w, q["q"], limit=60)
        order: list[int] = []
        for h in found.hits:
            n = by_tid.get(h.transcript_id)
            if n is not None and n not in order:
                order.append(n)
        ranked.append(order)
        scores.append([(by_tid.get(h.transcript_id), h.score) for h in found.hits])
    return ranked, scores


def test_quality_on_the_benchmark_set(client, monkeypatch):
    answers, queries = bench.load_testset()
    ws, proj = make_project(client, "Real model quality")
    pid = proj["id"]
    by_tid = {}
    for n, a in enumerate(answers):
        t = client.post(f"/api/v1/projects/{pid}/transcripts",
                        json={"title": f"{a['key'][0]} {a['key'][1]}", "body": "Participant: " + a["text"]}).json()
        by_tid[uuid.UUID(t["id"])] = n
    _index(ws["id"])
    db, w = _ws(ws["id"])
    with db:
        st = meaning.status(db, w)
        assert st.state == "ready" and st.indexed == len(answers)
        monkeypatch.setattr(meaning.BuiltIn, "min_score", -1.0)
        ranked_all, scores = _ranked(db, w, queries, by_tid)
        monkeypatch.setattr(meaning.BuiltIn, "min_score", meaning.MIN_SCORE)
        ranked, _ = _ranked(db, w, queries, by_tid)
    keys = [a["key"] for a in answers]
    rel_scores, best_other = [], []
    for q, row in zip(queries, scores):
        rel = set(q["relevant"])
        rel_scores += [s for n, s in row[:10] if n is not None and keys[n] in rel]
        others = [s for n, s in row if n is not None and keys[n] not in rel]
        if others:
            best_other.append(others[0])
    q = lambda xs, p: sorted(xs)[int(p * (len(xs) - 1))]  # noqa: E731
    unfiltered = bench.score(ranked_all, answers, queries)["all"]
    filtered = bench.score(ranked, answers, queries)["all"]
    print(f"\nbge-small through Vaundro: unfiltered {unfiltered}, with MIN_SCORE {meaning.MIN_SCORE}: {filtered}")
    print(f"scores of right answers in the top 10: p5 {q(rel_scores, .05):.3f} p10 {q(rel_scores, .10):.3f} "
          f"median {statistics.median(rel_scores):.3f}")
    print(f"best wrong answer per search: p10 {q(best_other, .10):.3f} median {statistics.median(best_other):.3f} "
          f"p90 {q(best_other, .90):.3f}")
    assert unfiltered["r10"] >= 0.88, unfiltered      # the benchmark measured 0.91
    assert unfiltered["mrr"] >= 0.75, unfiltered       # and 0.82
    assert filtered["r10"] >= unfiltered["r10"] - 0.02, (filtered, unfiltered)  # the floor hides few right answers

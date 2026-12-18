"""Search by meaning (master plan step 64, docs/search-by-meaning.md).

Word search (app/search_view.py) finds the words typed. This finds passages and highlights that say the same thing
in other words ("too expensive" finds "the price was hard to justify"), by comparing vectors: lists of numbers that
a small language model makes from a piece of text, close together when two texts mean much the same.

Where the vectors come from, per workspace (``workspaces.meaning_search``):
- ``built_in`` (the default): bge-small-en-v1.5 running on this server through fastembed (ONNX Runtime, CPU, MIT
  licence), chosen in the step 64 benchmark (docs/semantic-search.md). No text leaves the server. It needs the
  ``meaning`` extra (in the Docker image) and is loaded into the app's memory, about 300 MB, the first time
  something is searched or indexed.
- ``own_key``: the embeddings endpoint of the workspace's own AI server, the one in its AI settings (OpenAI, Azure
  OpenAI, or any OpenAI-compatible server such as Ollama), with ``workspaces.meaning_model`` naming the model.
  Interview text then goes to that server when it is indexed, the way AI questions already send it. Anthropic has
  no embeddings API.
- ``off``: no vectors; the ones made before are deleted.

Where they are kept: ``meaning_items`` (one interview or one highlight, and the model that made its vectors) and
``meaning_vectors`` (one per passage, with offsets into ``transcripts.body``, or one per highlight), migration 0049.
They need Postgres's pgvector extension; without it the tables don't exist and search by meaning says so. Triggers
delete an item when its interview's or highlight's words change (an edit, a redaction), and a background thread
(``index_due``) makes new vectors for anything without them, newest first. Search uses only vectors made by the
workspace's current model, so right after a change of model the results fill in as the indexer catches up.

Search is an exact nearest-neighbour scan over one workspace's vectors (no approximate index), so it is never
less accurate than the benchmark and needs no tuning; at 384 numbers a passage a workspace of a few thousand
interviews still answers in well under a second.
"""
from __future__ import annotations

import importlib.util
import logging
import math
import os
import re
import threading
import time
import uuid
import zlib
from dataclasses import dataclass, field, replace
from typing import Callable, Protocol

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import engine
from app.models import Highlight, Project, Transcript, Workspace

log = logging.getLogger("vaundro.meaning")

BUILT_IN_NAME = "BAAI/bge-small-en-v1.5"   # fastembed's name for it (the ONNX copy Qdrant publishes)
BUILT_IN_ID = "bge-small-en-v1.5"          # what meaning_items.model records for it
# bge models find passages best when the search, and only the search, starts with this sentence.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
SOURCES = ("built_in", "own_key", "off")

MAX_RESULTS = 60            # passages and highlights looked at per search, closest first
MIN_SCORE = 0.55            # built-in model: cosine similarity below this is too far to show
CHUNK = 1200                # characters: longer passages are split at sentence ends (the model reads ~512 tokens)
BATCH = 32                  # texts per call to the model
OWN_KEY_PAUSE = 15 * 60     # after the workspace's own server fails, wait this long before trying it again


class Unavailable(Exception):
    """Search by meaning can't run for this workspace; the message says why, in words for its members."""

    def __init__(self, message: str, state: str):
        super().__init__(message)
        self.message = message
        self.state = state


class Embedder(Protocol):
    model_id: str

    def documents(self, texts: list[str]) -> list[list[float]]: ...

    def query(self, text: str) -> list[float]: ...


# --- the built-in model ---------------------------------------------------------------------------------------------

def model_installed() -> bool:
    """Whether the libraries for the built-in model are installed (the `meaning` extra)."""
    return importlib.util.find_spec("fastembed") is not None


def model_dir() -> str:
    d = get_settings().meaning_model_dir
    try:
        os.makedirs(d, exist_ok=True)
        if os.access(d, os.W_OK) or os.listdir(d):
            return d
    except OSError:
        pass
    return os.path.join(os.path.expanduser("~"), ".cache", "vaundro", "meaning")


class BuiltIn:
    """bge-small-en-v1.5 on this server's CPU. One copy per process, loaded on first use."""
    model_id = BUILT_IN_ID
    min_score = MIN_SCORE
    _model = None
    _lock = threading.Lock()

    @classmethod
    def load(cls):
        with cls._lock:
            if cls._model is None:
                from fastembed import TextEmbedding
                started = time.monotonic()
                cls._model = TextEmbedding(BUILT_IN_NAME, cache_dir=model_dir(),
                                           threads=max(1, get_settings().meaning_threads))
                log.info("search by meaning: model loaded in %.1fs", time.monotonic() - started)
            return cls._model

    def documents(self, texts: list[str]) -> list[list[float]]:
        model = self.load()
        return [[float(x) for x in v] for v in model.embed(texts, batch_size=BATCH)]

    def query(self, text_: str) -> list[float]:
        model = self.load()
        return [float(x) for x in next(iter(model.embed([QUERY_PREFIX + text_])))]


# --- the workspace's own AI server ----------------------------------------------------------------------------------

def _own_embedder(provider, model: str) -> "OwnKey":
    from app.ai.openai_compat import AzureOpenAIProvider

    url_of = (_azure_url if isinstance(provider, AzureOpenAIProvider) else (lambda p: p.base_url + "/embeddings"))
    return OwnKey(provider=replace(provider, model=model), url_of=url_of)


def _azure_url(p) -> str:
    from urllib.parse import quote, urlencode
    if p.api_version:
        return (f"{p.base_url}/openai/deployments/{quote(p.model, safe='')}/embeddings?"
                + urlencode({"api-version": p.api_version}))
    return p.base_url + "/openai/v1/embeddings"


@dataclass
class OwnKey:
    """An OpenAI-compatible `/embeddings` endpoint, reached with the workspace's own AI settings and key."""
    provider: object
    url_of: Callable

    @property
    def model_id(self) -> str:
        from app.ai.endpoints import host_of
        return f"own:{host_of(self.provider.base_url)}/{self.provider.model}"[:300]

    def _call(self, texts: list[str]) -> list[list[float]]:
        from app.ai import endpoints
        from app.ai.providers import AIError

        p = self.provider
        p._url = lambda: self.url_of(p)  # noqa: SLF001  (the same request code as chat, another path)
        p._not_found = lambda host: (f"The AI server at {host} didn't find the embeddings model {p.model!r}. Check "  # noqa: SLF001
                                     "the model name, for example text-embedding-3-small on OpenAI or "
                                     "nomic-embed-text on Ollama.")
        resp = p._post({"model": p.model, "input": texts})  # noqa: SLF001
        if resp.status_code >= 300:
            p._raise_for(resp)  # noqa: SLF001
        try:
            data = sorted(resp.json()["data"], key=lambda d: d.get("index", 0))
            out = [[float(x) for x in d["embedding"]] for d in data]
        except (ValueError, KeyError, TypeError):
            raise AIError(f"The AI server at {endpoints.host_of(p.base_url)} didn't answer like an embeddings API. "
                          "Check that the model is an embeddings model.", 502)
        if len(out) != len(texts) or not out or any(len(v) != len(out[0]) or not v for v in out):
            raise AIError("The AI server's embeddings answer was incomplete.", 502)
        return out

    def documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            out += self._call(texts[i:i + BATCH])
        return out

    def query(self, text_: str) -> list[float]:
        return self._call([text_])[0]


# --- tests ----------------------------------------------------------------------------------------------------------

_SAME = {  # words the fake model treats as meaning the same thing
    "expensive": "cost", "price": "cost", "pricing": "cost", "costs": "cost", "cost": "cost", "pricey": "cost",
    "afford": "cost", "budget": "cost", "money": "cost",
    "slow": "speed", "sluggish": "speed", "lag": "speed", "laggy": "speed", "loading": "speed", "wait": "speed",
    "confusing": "lost", "confused": "lost", "unclear": "lost", "lost": "lost", "understand": "lost",
}
_SKIP = {"the", "a", "an", "and", "or", "to", "of", "it", "is", "was", "i", "we", "too", "very", "that", "this",
         "for", "in", "on", "be", "so", "but", "with", "my", "our", "they", "just", "really"}


class Fake:
    """A stand-in model for tests: words in _SAME count as one concept, every other word as itself."""
    model_id = "fake-meaning"
    min_score = 0.1
    dims = 64

    def _vec(self, s: str) -> list[float]:
        v = [0.0] * self.dims
        for w in re.findall(r"[a-z]+", s.lower()):
            if w in _SKIP:
                continue
            v[zlib.crc32(_SAME.get(w, w).encode()) % self.dims] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def query(self, text_: str) -> list[float]:
        return self._vec(text_)


_override: Callable[[Session, Workspace], Embedder] | None = None


def set_embedder_override(fn: Callable[[Session, Workspace], Embedder] | None) -> None:
    """Tests: replace the model for every workspace (``lambda db, ws: Fake()``)."""
    global _override
    _override = fn


# --- what is available ----------------------------------------------------------------------------------------------

_tables_seen = False


def tables_ready(db: Session) -> bool:
    """Whether the vector tables exist (they do once Postgres has pgvector; see migration 0049)."""
    global _tables_seen
    if _tables_seen:
        return True
    _tables_seen = bool(db.execute(text("SELECT to_regclass('meaning_vectors') IS NOT NULL")).scalar())
    return _tables_seen


def pgvector_available(db: Session) -> bool:
    return bool(db.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar())


def _migration():
    """Migration 0049, whose SQL makes the vector tables (read from the file, as migrations aren't a package)."""
    from pathlib import Path
    for base in (Path(__file__).resolve().parents[1], Path.cwd()):
        f = base / "migrations" / "versions" / "0049_search_by_meaning.py"
        if f.exists():
            spec = importlib.util.spec_from_file_location("vaundro_migration_0049", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise RuntimeError("Run this from Vaundro's folder (the one with migrations/ in it).")


def setup(db: Session) -> str:
    """Create the extension and the tables after pgvector was installed later (``vaundro meaning setup``)."""
    if tables_ready(db):
        return "Search by meaning is already set up in this database."
    if not pgvector_available(db):
        return ("This Postgres has no pgvector. Install it (or use the pgvector/pgvector image of the same Postgres "
                "version), then run this again.")
    mig = _migration()
    db.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    db.execute(text(mig.VECTOR_SQL))
    db.commit()
    global _tables_seen
    _tables_seen = False
    return "Search by meaning is set up. Interviews are turned into vectors in the background from now on."


def server_status(db: Session) -> dict:
    """What /healthz/meaning shows: whether this server can search by meaning at all. No workspace data."""
    s = get_settings()
    has_vector = bool(db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar())
    ready = has_vector and tables_ready(db)
    return {
        "status": "ok" if ready and s.meaning_search and not s.demo_mode else "off",
        "enabled": bool(s.meaning_search) and not s.demo_mode,
        "pgvector": has_vector,
        "pgvector_available": pgvector_available(db),
        "tables": ready,
        "built_in_model": BUILT_IN_ID if model_installed() else None,
        "background": _thread is not None and _thread.is_alive(),
    }


_failed: dict[uuid.UUID, tuple[float, str]] = {}   # workspace -> (when, why) its own AI server last failed


def embedder_for(db: Session, ws: Workspace) -> Embedder:
    """The model this workspace searches with, or Unavailable with the reason."""
    s = get_settings()
    if s.demo_mode:
        raise Unavailable("Search by meaning isn't in the demo. On your own copy it runs on your own server.", "demo")
    if not s.meaning_search:
        raise Unavailable("Search by meaning is turned off on this server (MEANING_SEARCH=off).", "server_off")
    if ws.meaning_search == "off":
        raise Unavailable("Search by meaning is off for this workspace. An owner can turn it on in the workspace's "
                          "AI settings.", "off")
    if not tables_ready(db):
        raise Unavailable("Search by meaning needs the pgvector extension in this server's Postgres, which it "
                          "doesn't have yet. Word search works as usual.", "no_pgvector")
    if _override is not None:
        return _override(db, ws)
    if ws.meaning_search == "own_key":
        from app.ai.openai_compat import OpenAICompatProvider
        from app.ai.providers import AIError, get_provider
        if not ws.meaning_model:
            raise Unavailable("Search by meaning is set to use this workspace's own AI server, but no embeddings "
                              "model is named. An owner can set it in the AI settings.", "own_key_unset")
        try:
            provider = get_provider(db, ws.id)
        except AIError as e:
            raise Unavailable(f"Search by meaning can't use this workspace's own AI server: {e.message}", "own_key_unset")
        if not isinstance(provider, OpenAICompatProvider):
            raise Unavailable("Search by meaning with your own key needs an OpenAI-compatible or Azure OpenAI server "
                              "in the AI settings. Anthropic has no embeddings API.", "own_key_unset")
        return _own_embedder(provider, ws.meaning_model)
    if not model_installed():
        raise Unavailable("This server doesn't have the built-in search model installed (the `meaning` extra). "
                          "Word search works as usual.", "no_model")
    return BuiltIn()


def model_id_for(db: Session, ws: Workspace) -> str | None:
    try:
        return embedder_for(db, ws).model_id
    except Unavailable:
        return None


@dataclass
class Status:
    state: str                 # ready | preparing | failing | off | demo | server_off | no_pgvector | no_model | own_key_unset
    message: str = ""
    model_id: str | None = None
    indexed: int = 0           # interviews with vectors from the current model
    total: int = 0             # interviews in the workspace (or the scope asked about)

    @property
    def usable(self) -> bool:
        return self.state in ("ready", "preparing", "failing")

    @property
    def waiting(self) -> int:
        return max(0, self.total - self.indexed)


def status(db: Session, ws: Workspace, project_ids: list[uuid.UUID] | None = None) -> Status:
    """How far search by meaning is for a workspace (or some of its projects)."""
    try:
        emb = embedder_for(db, ws)
    except Unavailable as e:
        return Status(e.state, e.message)
    scope = "p.id = ANY(CAST(:pids AS uuid[]))" if project_ids is not None else "p.workspace_id = :ws"
    params = {"ws": ws.id, "pids": list(project_ids or []), "m": emb.model_id}
    total, indexed = db.execute(text(f"""
        SELECT count(*), count(i.id)
          FROM transcripts t JOIN projects p ON p.id = t.project_id
               LEFT JOIN meaning_items i ON i.transcript_id = t.id AND i.model = :m
         WHERE {scope}"""), params).one()
    failed = _failed.get(ws.id)
    if failed and time.time() - failed[0] < OWN_KEY_PAUSE and indexed < total:
        return Status("failing", f"Couldn't make vectors with the workspace's own AI server: {failed[1]}",
                      emb.model_id, indexed, total)
    state = "ready" if indexed >= total else "preparing"
    return Status(state, "", emb.model_id, indexed, total)


# --- indexing -------------------------------------------------------------------------------------------------------

def chunks(t: Transcript) -> list[tuple[int, int, int | None]]:
    """(start, end, start_ms) of the passages of an interview that get a vector each: its speaker turns or lines
    (search_view.passages), with long ones cut at sentence ends into pieces of about CHUNK characters."""
    from app.search_view import passages
    body = t.body or ""
    out = []
    for s, e, ms in passages(t):
        if e - s <= CHUNK:
            out.append((s, e, ms))
            continue
        cut = s
        for m in re.finditer(r"(?<=[.!?…])\s+", body[s:e]):
            if s + m.start() - cut >= CHUNK * 0.6:
                out.append((cut, s + m.start(), ms if cut == s else None))
                cut = s + m.end()
        while e - cut > CHUNK:   # no sentence ends: cut at a space
            sp = body.rfind(" ", cut, cut + CHUNK)
            sp = sp if sp > cut else cut + CHUNK
            out.append((cut, sp, ms if cut == s else None))
            cut = sp + 1 if body[sp:sp + 1] == " " else sp
        if body[cut:e].strip():
            out.append((cut, e, ms if cut == s else None))
    return [(s, e, ms) for s, e, ms in out if body[s:e].strip()]


def _vec_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6g}" for x in v) + "]"


def index_transcript(db: Session, ws: Workspace, t: Transcript, emb: Embedder) -> int:
    """Vectors for every passage of one interview (replacing any older ones). Commits. Returns the passage count."""
    pieces = chunks(t)
    body = t.body
    db.commit()  # no transaction held open while the model or the workspace's AI server works
    vecs = emb.documents([body[s:e] for s, e, _ in pieces]) if pieces else []
    db.execute(text("DELETE FROM meaning_items WHERE transcript_id = :t"), {"t": t.id})
    item = db.execute(text("""INSERT INTO meaning_items (workspace_id, transcript_id, model, passages)
                              VALUES (:ws, :t, :m, :n) RETURNING id"""),
                      {"ws": ws.id, "t": t.id, "m": emb.model_id, "n": len(pieces)}).scalar()
    if pieces:
        db.execute(text("""INSERT INTO meaning_vectors (item_id, start_offset, end_offset, start_ms, vec)
                           SELECT :item, s, e, ms, CAST(v AS vector)
                             FROM unnest(CAST(:s AS int[]), CAST(:e AS int[]), CAST(:ms AS int[]), CAST(:v AS text[]))
                                  AS u(s, e, ms, v)"""),
                   {"item": item, "s": [p[0] for p in pieces], "e": [p[1] for p in pieces],
                    "ms": [p[2] for p in pieces], "v": [_vec_literal(v) for v in vecs]})
    db.commit()
    return len(pieces)


def _highlight_text(h: Highlight) -> str:
    return h.text + (f"\n{h.note}" if h.note else "")


def index_highlights(db: Session, ws: Workspace, hls: list[Highlight], emb: Embedder) -> int:
    hls = [h for h in hls if (h.text or "").strip()]
    if not hls:
        return 0
    db.commit()  # no transaction held open while the model or the workspace's AI server works
    vecs = emb.documents([_highlight_text(h) for h in hls])
    ids = [h.id for h in hls]
    db.execute(text("DELETE FROM meaning_items WHERE highlight_id = ANY(CAST(:ids AS uuid[]))"), {"ids": ids})
    items = db.execute(text("""INSERT INTO meaning_items (workspace_id, highlight_id, model, passages)
                               SELECT :ws, h, :m, 1 FROM unnest(CAST(:ids AS uuid[])) AS u(h)
                               RETURNING id, highlight_id"""), {"ws": ws.id, "ids": ids, "m": emb.model_id}).all()
    by_h = {hid: iid for iid, hid in items}
    db.execute(text("""INSERT INTO meaning_vectors (item_id, vec)
                       SELECT i, CAST(v AS vector) FROM unnest(CAST(:i AS uuid[]), CAST(:v AS text[])) AS u(i, v)"""),
               {"i": [by_h[h.id] for h in hls], "v": [_vec_literal(v) for v in vecs]})
    db.commit()
    return len(hls)


def _pending_transcripts(db: Session, ws: Workspace, model: str, limit: int) -> list[uuid.UUID]:
    return list(db.scalars(text("""
        SELECT t.id FROM transcripts t JOIN projects p ON p.id = t.project_id
         WHERE p.workspace_id = :ws
           AND NOT EXISTS (SELECT 1 FROM meaning_items i WHERE i.transcript_id = t.id AND i.model = :m)
         ORDER BY t.created_at DESC LIMIT :n"""), {"ws": ws.id, "m": model, "n": limit}))


def _pending_highlights(db: Session, ws: Workspace, model: str, limit: int) -> list[uuid.UUID]:
    return list(db.scalars(text("""
        SELECT h.id FROM highlights h JOIN projects p ON p.id = h.project_id
         WHERE p.workspace_id = :ws
           AND NOT EXISTS (SELECT 1 FROM meaning_items i WHERE i.highlight_id = h.id AND i.model = :m)
         ORDER BY h.created_at DESC LIMIT :n"""), {"ws": ws.id, "m": model, "n": limit}))


def index_workspace(db: Session, ws: Workspace, *, interviews: int = 10, highlights: int = 200) -> int:
    """Make vectors for up to `interviews` interviews and `highlights` highlights that have none from the
    workspace's current model. Returns how many items were made. Raises Unavailable or AIError."""
    from app.ai.providers import AIError

    emb = embedder_for(db, ws)
    done = 0
    try:
        for tid in _pending_transcripts(db, ws, emb.model_id, interviews):
            t = db.get(Transcript, tid)
            if t is not None:
                index_transcript(db, ws, t, emb)
                done += 1
        hids = _pending_highlights(db, ws, emb.model_id, highlights)
        if hids:
            hls = list(db.scalars(select(Highlight).where(Highlight.id.in_(hids))))
            done += index_highlights(db, ws, hls, emb)
    except AIError as e:
        db.rollback()
        _failed[ws.id] = (time.time(), e.message)
        raise
    _failed.pop(ws.id, None)
    # Vectors from a model the workspace no longer uses: dropped once the current model has caught up.
    if done == 0:
        db.execute(text("DELETE FROM meaning_items WHERE workspace_id = :ws AND model <> :m"),
                   {"ws": ws.id, "m": emb.model_id})
        db.commit()
    return done


def index_due(db: Session) -> int:
    """One round over every workspace with search by meaning on. Safe in more than one process: only one indexes
    at a time (an advisory lock). Returns how many interviews and highlights got vectors."""
    s = get_settings()
    if s.demo_mode or not s.meaning_search or not tables_ready(db):
        return 0
    with engine.connect() as lock:  # its own connection: the session's commits hand theirs back to the pool
        if not lock.scalar(text("SELECT pg_try_advisory_lock(hashtext('vaundro.meaning'))")):
            return 0
        try:
            return _index_round(db)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(hashtext('vaundro.meaning'))"))


# A workspace that had nothing to index is looked at again only when it has an interview or highlight with no
# vectors at all (new or edited), or after RECHECK (a changed model or AI server): not every round, which made a
# few queries per workspace every 20 seconds however idle.
RECHECK = 10 * 60
_settled: dict[uuid.UUID, float] = {}  # workspace -> when it last had nothing to index

_NEW_ITEMS = text("""
    SELECT p.workspace_id FROM transcripts t JOIN projects p ON p.id = t.project_id
     WHERE NOT EXISTS (SELECT 1 FROM meaning_items i WHERE i.transcript_id = t.id)
    UNION
    SELECT p.workspace_id FROM highlights h JOIN projects p ON p.id = h.project_id
     WHERE btrim(h.text) <> '' AND NOT EXISTS (SELECT 1 FROM meaning_items i WHERE i.highlight_id = h.id)""")


def _index_round(db: Session) -> int:
    from app.ai.providers import AIError

    done = 0
    try:
        fresh = set(db.scalars(_NEW_ITEMS))
        for ws in db.scalars(select(Workspace).where(Workspace.meaning_search != "off").order_by(Workspace.created_at)):
            if ws.id not in fresh and time.time() - _settled.get(ws.id, 0) < RECHECK:
                continue
            failed = _failed.get(ws.id)
            if failed and time.time() - failed[0] < OWN_KEY_PAUSE:
                continue
            try:
                n = index_workspace(db, ws)
                done += n
                if n == 0:
                    _settled[ws.id] = time.time()
                else:
                    _settled.pop(ws.id, None)
            except Unavailable:
                _settled[ws.id] = time.time()
                continue
            except AIError as e:
                log.warning("search by meaning: workspace %s: %s", ws.id, e.message)
            except Exception:  # noqa: BLE001  (one workspace mustn't stop the others)
                db.rollback()
                _failed[ws.id] = (time.time(), "Something went wrong on the server. It tries again later.")
                log.exception("search by meaning: indexing failed")
    finally:
        db.commit()
    return done


def forget_workspace(db: Session, ws: Workspace) -> None:
    if tables_ready(db):
        db.execute(text("DELETE FROM meaning_items WHERE workspace_id = :ws"), {"ws": ws.id})


def set_source(db: Session, ws: Workspace, source: str, model: str | None = None) -> None:
    """An owner's choice. Turning it off deletes the vectors; the caller commits and records it in the audit log."""
    if source not in SOURCES:
        raise ValueError(source)
    model = " ".join((model or "").split())[:200] or None
    ws.meaning_search = source
    ws.meaning_model = model if source == "own_key" else ws.meaning_model
    _failed.pop(ws.id, None)
    _settled.pop(ws.id, None)  # its model may have changed: index it on the next round
    if source == "off":
        forget_workspace(db, ws)


_thread: threading.Thread | None = None
_stop = threading.Event()


def _loop(interval: float) -> None:
    from app.db import SessionLocal
    while not _stop.wait(interval):
        try:
            with SessionLocal() as db:
                while index_due(db) and not _stop.is_set():
                    pass
        except Exception:  # noqa: BLE001  (keep the thread alive; the next round tries again)
            log.exception("search by meaning: indexer failed")


def start_background(interval: float = 20) -> bool:
    global _thread
    s = get_settings()
    if s.demo_mode or not s.meaning_search or not s.meaning_background or (_thread and _thread.is_alive()):
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(interval,), name="meaning-index", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()


# --- searching ------------------------------------------------------------------------------------------------------

@dataclass
class Hit:
    project_id: uuid.UUID
    transcript_id: uuid.UUID | None
    highlight_id: uuid.UUID | None
    start_offset: int | None
    end_offset: int | None
    start_ms: int | None
    score: float


@dataclass
class Found:
    hits: list[Hit] = field(default_factory=list)
    model_id: str | None = None


def find(db: Session, ws: Workspace, q: str, *, project_id: uuid.UUID | None = None, hidden=(),
         conditions: list[str] | None = None, params: dict | None = None, limit: int = MAX_RESULTS) -> Found:
    """The passages and highlights of a workspace (or one project of it) closest in meaning to `q`, closest first.

    ``conditions``: extra SQL on ``p`` (project), ``t`` (the interview, also a highlight's), ``h`` (the highlight,
    NULL for a passage) and ``i`` (the item), with their ``params``. Raises Unavailable."""
    emb = embedder_for(db, ws)
    q = " ".join(q.split())[:500]
    if not q:
        return Found([], emb.model_id)
    qv = emb.query(q)
    conds = ["i.workspace_id = :ws", "i.model = :m", "p.workspace_id = :ws",
             "p.id <> ALL(CAST(:hidden AS uuid[]))", *(conditions or [])]
    args = {**(params or {}), "ws": ws.id, "m": emb.model_id, "hidden": list(hidden), "qv": _vec_literal(qv),
            "lim": limit}
    if project_id:
        conds.append("p.id = :scope_pid")
        args["scope_pid"] = project_id
    rows = db.execute(text(f"""
        SELECT p.id AS project_id, coalesce(i.transcript_id, h.transcript_id) AS transcript_id, i.highlight_id,
               v.start_offset, v.end_offset, v.start_ms, 1 - (v.vec <=> CAST(:qv AS vector)) AS score
          FROM meaning_vectors v JOIN meaning_items i ON i.id = v.item_id
               LEFT JOIN highlights h ON h.id = i.highlight_id
               LEFT JOIN transcripts t ON t.id = coalesce(i.transcript_id, h.transcript_id)
               JOIN projects p ON p.id = coalesce(h.project_id, t.project_id)
         WHERE {' AND '.join(conds)}
         ORDER BY v.vec <=> CAST(:qv AS vector) LIMIT :lim"""), args).mappings().all()
    floor = getattr(emb, "min_score", -1.0)  # an own model's scores aren't known: its closest results, unfiltered
    hits = [Hit(**r) for r in rows if r["score"] >= floor]
    return Found(hits, emb.model_id)

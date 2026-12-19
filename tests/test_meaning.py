"""Search by meaning (app/meaning.py): vectors in pgvector, kept in step with edits, searched from the search page
and the API, and the owner's setting. A small stand-in model (meaning.Fake) stands in for bge-small here;
tests/test_meaning_real.py runs the real one."""
import html
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import select, text

from app import meaning
from app.db import SessionLocal
from app.models import AuditEvent, Workspace
from tests.helpers import make_project
from tests.test_private_projects import join

GRACE = ("Interviewer: How did the first month go?\n"
         "Grace: Honestly the price put me off. I nearly cancelled after the trial.\n"
         "Interviewer: And the app itself?\n"
         "Grace: Every screen was sluggish on my old phone.\n"
         "Interviewer: Anything else?\n"
         "Grace: The recipes were lovely, the kids ate everything.")
TOM = ("Interviewer: Why did you leave?\n"
       "Tom: I couldn't afford it once my hours were cut.\n"
       "Tom: Otherwise it was great.")


@pytest.fixture(autouse=True)
def fake_model():
    meaning.set_embedder_override(lambda db, ws: meaning.Fake())
    yield
    meaning.set_embedder_override(None)
    meaning._failed.clear()
    meaning._settled.clear()


def _ws(wid) -> Workspace:
    db = SessionLocal()
    return db, db.get(Workspace, uuid.UUID(wid))


def _index(wid) -> int:
    db, ws = _ws(wid)
    with db:
        total = 0
        while n := meaning.index_workspace(db, ws):
            total += n
        return total


def _set_body(tid, body):
    with SessionLocal() as db:
        db.execute(text("UPDATE transcripts SET body = :b WHERE id = :t"), {"b": body, "t": tid})
        db.commit()


def _setup(client, name="Meaning study"):
    ws, proj = make_project(client, name)
    pid = proj["id"]
    g = client.post(f"/api/v1/projects/{pid}/transcripts", json={
        "title": "Grace, cooking for one", "participant": "Grace Mbeki", "body": GRACE}).json()
    t = client.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "Tom call", "body": TOM}).json()
    s = GRACE.index("Every screen was sluggish")
    phrase = "Every screen was sluggish on my old phone."
    tag = client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": "Speed"}).json()
    h = client.post(f"/api/v1/projects/{pid}/highlights", json={
        "transcript_id": g["id"], "start_offset": s, "end_offset": s + len(phrase), "tag_ids": [tag["id"]]}).json()
    return ws, proj, g, t, tag, h


def test_the_migration_made_the_tables(client):
    with SessionLocal() as db:
        assert meaning.tables_ready(db)
        assert db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar()
    r = client.get("/healthz/meaning").json()
    assert r["pgvector"] and r["tables"] and r["enabled"]


def test_finds_what_was_said_in_other_words(client):
    ws, proj, g, t, tag, h = _setup(client)
    pid = proj["id"]
    # Before the vectors are made, the page says so and finds nothing by meaning yet.
    page = client.get(f"/p/{pid}/search", params={"q": "too expensive", "by": "meaning"}).text
    assert "0 of 2 interviews ready" in page
    assert _index(ws["id"]) == 3                       # two interviews and one highlight
    assert _index(ws["id"]) == 0                       # nothing left to do

    words = client.get(f"/p/{pid}/search", params={"q": "expensive"}).text
    assert "Nothing matched" in words
    assert 'name="by" value="meaning"' in words        # search by meaning is offered
    page = client.get(f"/p/{pid}/search", params={"q": "too expensive", "by": "meaning"}).text
    assert "Honestly the price put me off" in page and "afford it once my hours were cut" in page
    assert "recipes were lovely" not in page
    assert "interviews ready" not in page
    at = re.search(rf'/t/{g["id"]}\?at=(\d+)-(\d+)#found', page)
    assert at and "price put me off" in GRACE[int(at[1]):int(at[2])]

    # The highlight answers for its own words, and the passage it covers isn't listed twice.
    slow = client.get(f"/p/{pid}/search", params={"q": "laggy and slow", "by": "meaning"}).text
    assert f'#h-{h["id"]}' in slow and slow.count("sluggish on my old phone") == 1
    assert 'class="badge">Highlight' in slow

    # Filters work as in word search.
    only = client.get(f"/p/{pid}/search", params={"q": "laggy", "by": "meaning", "tag": tag["id"]}).text
    assert f'#h-{h["id"]}' in only and 'badge">Transcript' not in only
    none = client.get(f"/p/{pid}/search", params={"q": "laggy", "by": "meaning", "only": "transcripts",
                                                  "interview": t["id"]}).text
    assert "Nothing came close enough in meaning" in none

    # Workspace search and saved searches keep `by`.
    wide = client.get(f"/w/{ws['slug']}/search", params={"q": "money worries", "by": "meaning"}).text
    assert "afford it once my hours were cut" in wide
    r = client.post(f"/w/{ws['slug']}/saved-searches", data={"q": "money worries", "by": "meaning",
                                                             "name": "Cost by meaning"}, follow_redirects=False)
    assert r.status_code == 303
    assert "by=meaning" in client.get(f"/w/{ws['slug']}/search").text


def test_api_search_by_meaning(client):
    ws, proj, g, t, tag, h = _setup(client, "Meaning API")
    _index(ws["id"])
    hits = client.get(f"/api/v1/projects/{proj['id']}/search", params={"q": "too expensive", "by": "meaning"}).json()
    kinds = {(x["kind"], x["id"]) for x in hits}
    assert ("transcript", g["id"]) in kinds and ("transcript", t["id"]) in kinds
    assert len(hits) == len(kinds)                     # one hit per interview, its closest passage
    assert all(-1 <= x["rank"] <= 1 for x in hits)
    assert "price" in next(x for x in hits if x["id"] == g["id"])["snippet"]
    tagged = client.get(f"/api/v1/workspaces/{ws['id']}/search",
                        params={"q": "slow", "by": "meaning", "tag_id": tag["id"]}).json()
    assert [x["id"] for x in tagged] == [h["id"]]
    words = client.get(f"/api/v1/projects/{proj['id']}/search", params={"q": "expensive"}).json()
    assert words == []


def test_edits_are_searched_as_they_are_now(client):
    ws, proj, g, t, tag, h = _setup(client, "Meaning edits")
    pid = proj["id"]
    _index(ws["id"])
    new = TOM.replace("I couldn't afford it once my hours were cut.", "I moved abroad.")
    _set_body(t["id"], new)                             # as a correction or a redaction does
    with SessionLocal() as db:
        n = db.execute(text("SELECT count(*) FROM meaning_items WHERE transcript_id = :t"), {"t": t["id"]}).scalar()
    assert n == 0                                       # the trigger let the old vectors go
    page = client.get(f"/p/{pid}/search", params={"q": "money", "by": "meaning"}).text
    assert "1 of 2 interviews ready" in page and "afford" not in page
    _index(ws["id"])
    page = client.get(f"/p/{pid}/search", params={"q": "money", "by": "meaning"}).text
    assert "afford" not in page and "price put me off" in page
    # A highlight's note counts, and editing it makes it again.
    client.patch(f"/api/v1/projects/{pid}/highlights/{h['id']}", json={"note": "Costs too much on top"})
    _index(ws["id"])
    page = client.get(f"/p/{pid}/search", params={"q": "budget", "by": "meaning", "only": "highlights"}).text
    assert f'#h-{h["id"]}' in page
    # Deleting an interview deletes its vectors.
    client.delete(f"/api/v1/projects/{pid}/transcripts/{g['id']}")
    with SessionLocal() as db:
        n = db.execute(text("SELECT count(*) FROM meaning_items WHERE transcript_id = :t"), {"t": g["id"]}).scalar()
    assert n == 0


def test_private_projects_stay_out(client, new_client):
    ws, proj, g, t, tag, h = _setup(client, "Meaning private")
    other = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Open one"}).json()
    client.post(f"/api/v1/projects/{other['id']}/transcripts",
                json={"title": "Open call", "body": "Bo: The pricing page scared me."})
    _index(ws["id"])
    assert client.post(f"/p/{proj['id']}/private").status_code in (200, 303)
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    page = ed.get(f"/w/{ws['slug']}/search", params={"q": "expensive", "by": "meaning"}).text
    assert "pricing page scared me" in page and "price put me off" not in page and "afford" not in page
    api = ed.get(f"/api/v1/workspaces/{ws['id']}/search", params={"q": "expensive", "by": "meaning"}).json()
    assert {x["project_id"] for x in api} == {other["id"]}
    assert ed.get(f"/p/{proj['id']}/search", params={"q": "expensive", "by": "meaning"}).status_code == 404


def test_owner_setting(client, new_client):
    ws, proj, g, t, tag, h = _setup(client, "Meaning setting")
    _index(ws["id"])
    page = client.get(f"/w/{ws['slug']}/ai-settings").text
    assert 'id="meaning-search"' in page and "Ready: all 2 interviews" in page
    ed = new_client()
    join(ws["id"], ed.email, "editor")
    assert 'id="meaning-search"' not in ed.get(f"/w/{ws['slug']}/ai-settings").text
    assert ed.post(f"/w/{ws['slug']}/meaning-search", data={"source": "off"}).status_code == 403
    assert ed.put(f"/api/v1/workspaces/{ws['id']}/meaning-search", json={"source": "off"}).status_code == 403

    r = client.post(f"/w/{ws['slug']}/meaning-search", data={"source": "off"}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        n = db.execute(text("SELECT count(*) FROM meaning_items WHERE workspace_id = :w"), {"w": ws["id"]}).scalar()
        ev = db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]),
                                                 AuditEvent.action == "meaning_search.settings")).all()
    assert n == 0 and len(ev) == 1
    page = client.get(f"/p/{proj['id']}/search", params={"q": "expensive", "by": "meaning"}).text
    assert "off for this workspace" in page and "Search these words instead" in page
    words = client.get(f"/p/{proj['id']}/search", params={"q": "price"}).text
    assert 'name="by" value="meaning"' not in words     # not offered while off
    assert client.get(f"/api/v1/projects/{proj['id']}/search",
                      params={"q": "price", "by": "meaning"}).status_code == 409
    db, w = _ws(ws["id"])
    with db, pytest.raises(meaning.Unavailable):        # an "off" workspace gets nothing made
        meaning.index_workspace(db, w)

    # Own key needs a model name.
    r = client.put(f"/api/v1/workspaces/{ws['id']}/meaning-search", json={"source": "own_key"})
    assert r.status_code == 422 and "embeddings model" in r.text
    r = client.put(f"/api/v1/workspaces/{ws['id']}/meaning-search", json={"source": "built_in"})
    assert r.status_code == 200 and r.json()["state"] == "preparing" and r.json()["interviews"] == 2


def test_demo_and_server_switch(client, monkeypatch):
    from app.config import get_settings
    ws, proj, *_ = _setup(client, "Meaning switches")
    s = get_settings()
    monkeypatch.setattr(s, "meaning_search", False)
    page = client.get(f"/p/{proj['id']}/search", params={"q": "price", "by": "meaning"}).text
    assert "turned off on this server" in page
    assert client.get("/healthz/meaning").json()["status"] == "off"
    monkeypatch.setattr(s, "meaning_search", True)
    monkeypatch.setattr(s, "demo_mode", True)
    db, w = _ws(ws["id"])
    with db:
        assert meaning.status(db, w).state == "demo"
        assert meaning.index_due(db) == 0


def test_no_pgvector_means_word_search_only(client, monkeypatch):
    ws, proj, *_ = _setup(client, "Meaning without pgvector")
    monkeypatch.setattr(meaning, "_tables_seen", False)
    monkeypatch.setattr(meaning, "tables_ready", lambda db: False)
    page = client.get(f"/p/{proj['id']}/search", params={"q": "price", "by": "meaning"}).text
    assert "pgvector" in page and "Search these words instead" in page
    words = client.get(f"/p/{proj['id']}/search", params={"q": "price"}).text
    assert "put me off" in words and 'name="by" value="meaning"' not in words


def test_vectors_are_not_exported_or_put_in_the_bin():
    from app import export, recycle_bin
    assert {"meaning_items", "meaning_vectors"} <= set(export.NOT_EXPORTED)
    assert {"meaning_items", "meaning_vectors"} <= recycle_bin.SKIP_TABLES


def test_chunks_cover_long_turns():
    from app.models import Transcript
    long = "Ana: " + " ".join(f"Sentence number {i} is about nothing much at all." for i in range(200))
    t = Transcript(body="Bo: Hi.\n" + long, title="x")
    parts = meaning.chunks(t)
    assert len(parts) > 3
    assert all(0 <= s < e <= len(t.body) and e - s <= meaning.CHUNK + 200 for s, e, _ in parts)
    covered = sum(e - s for s, e, _ in parts)
    assert covered >= len(t.body) - 50 * len(parts)


# --- the workspace's own AI server ----------------------------------------------------------------------------------

class EmbeddingsServer:
    """Answers POST …/embeddings like OpenAI, with the stand-in model's vectors."""

    def __init__(self):
        self.requests = []
        self.reply = None
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                srv.requests.append({"path": self.path, "headers": dict(self.headers.items()), "body": body})
                if srv.reply:
                    status, data = srv.reply
                elif not self.path.endswith("/embeddings"):
                    status, data = 404, {"error": {"message": "not found"}}
                else:
                    vecs = meaning.Fake().documents(body["input"])
                    status, data = 200, {"object": "list", "model": body["model"], "data": [
                        {"object": "embedding", "index": i, "embedding": v} for i, v in reversed(list(enumerate(vecs)))]}
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_own_key(client, monkeypatch):
    from app.config import get_settings
    meaning.set_embedder_override(None)                 # the real code path, against a local server
    from pydantic import SecretStr
    monkeypatch.setattr(get_settings(), "ai_allow_private_urls", True)
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr("test-secret"))
    srv = EmbeddingsServer()
    try:
        ws, proj, g, t, tag, h = _setup(client, "Meaning own key")
        r = client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings",
                       json={"provider": "openai", "base_url": srv.url, "model": "chat-model",
                             "api_key": "sk-test-0123456789-OWNKEYTAIL"})
        assert r.status_code == 200, r.text
        r = client.post(f"/w/{ws['slug']}/meaning-search", data={"source": "own_key", "model": "embed-small"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert _index(ws["id"]) == 3
        assert srv.requests and all(x["path"] == "/v1/embeddings" for x in srv.requests)
        assert all(x["body"]["model"] == "embed-small" for x in srv.requests)
        assert all(x["headers"].get("authorization") == "Bearer sk-test-0123456789-OWNKEYTAIL" for x in srv.requests)
        page = client.get(f"/p/{proj['id']}/search", params={"q": "too expensive", "by": "meaning"}).text
        assert "price put me off" in page
        with SessionLocal() as db:
            models = db.execute(text("SELECT DISTINCT model FROM meaning_items WHERE workspace_id = :w"),
                                {"w": ws["id"]}).scalars().all()
        assert models == [f"own:127.0.0.1:{srv.httpd.server_address[1]}/embed-small"]

        # A failing server: word search goes on, the page says why, and the key never shows.
        _set_body(t["id"], TOM + "\nTom: Bye.")
        srv.reply = (401, {"error": {"message": "Incorrect API key provided: sk-test-0123456789-OWNKEYTAIL"}})
        from app.ai.providers import AIError
        db, w = _ws(ws["id"])
        with db, pytest.raises(AIError) as e:
            meaning.index_workspace(db, w)
        assert "OWNKEYTAIL" not in e.value.message
        page = html.unescape(client.get(f"/p/{proj['id']}/search", params={"q": "price", "by": "meaning"}).text)
        assert "Couldn't search by meaning just now" in page and "OWNKEYTAIL" not in page
        assert "Search these words instead" in page
        srv.reply = None
        page = html.unescape(client.get(f"/p/{proj['id']}/search", params={"q": "price", "by": "meaning"}).text)
        assert "Couldn't make vectors" in page and "1 of 2" not in page and "price put me off" in page
        assert "OWNKEYTAIL" not in client.get(f"/w/{ws['slug']}/ai-settings").text

        # Anthropic has no embeddings API: the owner is told.
        client.put(f"/api/v1/workspaces/{ws['id']}/ai-settings",
                   json={"provider": "anthropic", "api_key": "sk-ant-test-0123456789"})
        out = client.get(f"/api/v1/workspaces/{ws['id']}/meaning-search").json()
        assert out["state"] == "own_key_unset" and "Anthropic" in out["message"]
    finally:
        srv.close()


def test_rounds_skip_idle_workspaces_and_release_the_lock(client, monkeypatch):
    # an idle workspace isn't queried every 20 s; a new interview makes it due again; the lock never stays held
    ws, proj, *_ = _setup(client, "Meaning rounds")
    looked_at = []
    real = meaning.index_workspace
    monkeypatch.setattr(meaning, "index_workspace", lambda db, w: looked_at.append(str(w.id)) or real(db, w))
    with SessionLocal() as db:
        while meaning.index_due(db):
            pass
        looked_at.clear()
        meaning.index_due(db)
        assert ws["id"] not in looked_at  # nothing new: left alone until RECHECK
        client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "New call", "body": TOM + " More."})
        assert meaning.index_due(db) >= 1 and ws["id"] in looked_at
        assert db.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")) == 0

"""Public demo mode (DEMO_MODE=true): throwaway copies, blocked actions, prepared AI, cleanup."""
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import demo_mode
from app.config import get_settings
from app.db import SessionLocal
from app.models import AIResult, AuditEvent, Highlight, Project, Transcript, TranscriptView, User, Workspace
from tests.conftest import MAIN_EMAIL, ORIGIN


@pytest.fixture
def demo(monkeypatch, client):
    """Demo mode on for one test. `client` runs first so the main account exists."""
    s = get_settings()
    monkeypatch.setattr(s, "demo_mode", True)
    monkeypatch.setattr(demo_mode, "limiter", demo_mode.StartLimiter())
    made = []

    def visitor():
        c = TestClient(client.app, headers=ORIGIN)
        made.append(c)
        return c

    yield visitor
    for c in made:
        c.close()


def start(c, headers=None) -> str:
    r = c.post("/demo/start", follow_redirects=False, headers=headers)
    assert r.status_code == 303, r.text
    assert re.fullmatch(r"/p/[0-9a-f-]{36}", r.headers["location"])
    return r.headers["location"]


def test_off_by_default(client):
    assert client.post("/demo/start", follow_redirects=False).status_code == 404


def test_start_page_and_sandbox(demo):
    c = demo()
    page = c.get("/")  # signed out: lands on the start page
    assert "Start the demo" in page.text and "Password" not in page.text
    url = start(c)
    p = c.get(url)
    assert p.status_code == 200
    assert "Why customers cancel" in p.text and "Mina Okafor, nurse on shifts" in p.text
    assert "This is the Vaundro demo" in p.text
    assert "Upload transcripts" not in p.text
    pid = url.rsplit("/", 1)[1]
    with SessionLocal() as db:
        project = db.get(Project, pid)
        assert db.query(Transcript).filter_by(project_id=project.id).count() == 5
        hl = db.scalars(select(Highlight).where(Highlight.project_id == project.id)).all()
        assert len(hl) == 25 and all(h.transcript_id and h.tags for h in hl)  # every quote found and tagged
        results = db.scalars(select(AIResult).where(AIResult.project_id == project.id)).all()
        assert sorted(r.kind for r in results) == ["answer"] * 2 + ["summary"] * 5 + ["themes"]
        themes = next(r for r in results if r.kind == "themes").result["themes"]
        assert len(themes) == 6 and all(len(t["highlights"]) >= 2 for t in themes)
        for r in results:  # every prepared quote is really in the interviews
            if r.kind == "summary":
                assert all(kp["verified"] for kp in r.result["key_points"]), r.result
            if r.kind == "answer":
                assert r.result["citations"] and all(ct["verified"] for ct in r.result["citations"]), r.result
        assert {r.provider for r in results} == {"demo"}
        others = db.scalars(select(Project).where(Project.workspace_id == project.workspace_id,
                                                  Project.id != project.id)).all()
        assert [o.name for o in others] == ["Invoicing onboarding study"]
        inv = db.scalars(select(AIResult).where(AIResult.project_id == others[0].id)).all()
        assert [r.kind for r in inv] == ["themes"] and len(inv[0].result["themes"]) == 4
        # No made-up source links: demo highlights carry no "Dovetail: <url>" line.
        notes = db.scalars(select(Highlight.note).join(Project)
                           .where(Project.workspace_id == project.workspace_id)).all()
        assert notes and not any(n and ("Dovetail:" in n or "http" in n) for n in notes)
    ai = c.get(url + "/ai")
    assert "prepared in advance" in ai.text and "Would people have stayed if pausing was easier?" in ai.text
    for q in demo_mode.sample_questions("Why customers cancel"):  # every prepared question is a button
        assert f'value="{q}"'.replace("'", "&#39;") in ai.text
    assert 'name="question" value="Why did customers cancel?"' in p.text  # and the first few on the project page


def test_every_prepared_answer_is_quoted_and_counted(demo):
    """Each prepared answer cites only quotes that are really in the interviews, and the answers stay careful."""
    c = demo()
    url = start(c)
    qs = demo_mode.sample_questions("Why customers cancel")
    assert len(qs) >= 8 and qs[0] == "Why did customers cancel?"
    for q in qs:
        r = c.post(f"{url}/ai/ask", data={"question": q}, follow_redirects=False)
        assert r.status_code == 303 and "msg=" not in r.headers["location"], (q, r.headers["location"])
    with SessionLocal() as db:
        answers = db.scalars(select(AIResult).where(AIResult.project_id == url.rsplit("/", 1)[1],
                                                    AIResult.kind == "answer")).all()
    assert sorted(a.result["question"] for a in answers) == sorted(qs)  # asking again reopens, never duplicates
    for a in answers:
        r = a.result
        assert r["citations"] and all(ct["verified"] for ct in r["citations"]), r
        n = len(r["citations"])
        assert set(map(int, re.findall(r"\[(\d+)\]", r["answer"]))) == set(range(1, n + 1)), r["answer"]
    pausing = next(a.result for a in answers if a.result["question"].startswith("Would people have stayed"))
    assert "three of the five" not in pausing["answer"] and "Kenji" in pausing["answer"]
    spec = next(s for _, s in demo_mode._load_projects() if s["name"] == "Why customers cancel")
    for th in spec["ai"]["themes"]:
        assert "Three of five" not in th["description"], th["name"]


def test_other_wordings_and_suggestions(demo):
    c = demo()
    url = start(c)
    for q in ["why did people cancel", "Why do users leave?", "What made people cancel?"]:
        r = c.post(f"{url}/ai/ask", data={"question": q}, follow_redirects=False)
        assert "msg=" not in r.headers["location"], q
    r = c.post(f"{url}/ai/ask", data={"question": "Did the price of the boxes put people off?"}, follow_redirects=False)
    loc = r.headers["location"]
    assert "msg=" in loc and "try=" in loc
    page = c.get(loc)
    assert "The demo has prepared answers for the questions above only" in page.text
    closest = demo_mode.sample_questions("Why customers cancel")[int(re.search(r"try=(\d+)", loc).group(1))]
    assert closest == "How much did price matter?"
    assert page.text.index(f'value="{closest}"') < page.text.index('value="What do people miss about Larder?"')
    r = c.post(f"{url}/ai/ask", data={"question": "zzz qqq"}, follow_redirects=False)
    assert "msg=" in r.headers["location"] and "try=" not in r.headers["location"]
    assert c.get(f"{url}/ai?try=99,abc,-1").status_code == 200  # nonsense indexes are ignored


def test_visitors_edit_only_their_own_copy(demo):
    a, b = demo(), demo()
    url_a, url_b = start(a), start(b)
    assert url_a != url_b
    assert b.get(url_a).status_code == 404
    with SessionLocal() as db:
        t = db.scalars(select(Transcript).where(Transcript.project_id == url_a.rsplit("/", 1)[1])).first()
        h = db.scalars(select(Highlight).where(Highlight.transcript_id == t.id)).first()
    r = a.post(f"{url_a}/t/{t.id}/highlights", json={"start": 0, "end": 20, "new_tags": ["My tag"]})
    assert r.status_code == 201
    r = a.post(f"{url_a}/h/{h.id}/note", data={"note": "Worth a follow-up"}, follow_redirects=False)
    assert r.status_code == 303
    assert b.post(f"{url_a}/h/{h.id}/note", data={"note": "x"}).status_code == 404


@pytest.mark.parametrize("path", ["/p/{pid}/transcripts/paste", "/p/{pid}/import", "/account/tokens",
                                  "/account/password", "/account/delete", "/workspaces", "/w/{slug}/members/invite",
                                  "/w/{slug}/ai-settings", "/w/{slug}/delete", "/login", "/signup", "/setup"])
def test_blocked_posts(demo, path):
    c = demo()
    url = start(c)
    pid = url.rsplit("/", 1)[1]
    with SessionLocal() as db:
        slug = db.get(Workspace, db.get(Project, pid).workspace_id).slug
    r = c.post(path.format(pid=pid, slug=slug), data={"name": "x", "email": "a@b.co", "title": "t", "body": "b"},
               headers={"referer": f"http://testserver{url}"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith(url + "?msg=")


def test_blocked_uploads_and_api_writes(demo):
    c = demo()
    url = start(c)
    pid = url.rsplit("/", 1)[1]
    r = c.post(f"{url}/transcripts/upload", files={"files": ("a.txt", b"Me: hi")}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    with SessionLocal() as db:
        assert db.query(Transcript).filter_by(project_id=pid).count() == 5
    assert c.get(f"/api/v1/projects/{pid}/transcripts").status_code == 200  # reading still works
    r = c.post(f"/api/v1/projects/{pid}/transcripts", json={"title": "x", "body": "y"})
    assert r.status_code == 403 and "demo" in r.json()["detail"]
    assert c.get("/setup", follow_redirects=False).headers["location"] == "/"
    assert c.get("/signup", follow_redirects=False).status_code == 303


def test_ai_uses_prepared_answers_never_a_key(demo, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-never-be-used")
    c = demo()
    url = start(c)
    pid = url.rsplit("/", 1)[1]
    r = c.post(f"{url}/ai/ask", data={"question": "how much did PRICE matter"}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" not in r.headers["location"]
    r = c.post(f"{url}/ai/ask", data={"question": "What colour are the boxes?"}, follow_redirects=False)
    assert "msg=" in r.headers["location"] and "prepared%20answers" in r.headers["location"]
    assert "msg=" not in c.post(f"{url}/ai/themes", follow_redirects=False).headers["location"]
    from app.ai.providers import get_provider
    with SessionLocal() as db:
        ws_id = db.get(Project, pid).workspace_id
        assert isinstance(get_provider(db, ws_id), demo_mode.ScriptedProvider)
        assert {r.provider for r in db.scalars(select(AIResult).where(AIResult.project_id == pid))} == {"demo"}


def test_cleanup_deletes_copies_and_keeps_no_logs(demo):
    c = demo()
    url = start(c)
    pid = url.rsplit("/", 1)[1]
    with SessionLocal() as db:
        t = db.scalars(select(Transcript).where(Transcript.project_id == pid)).first()
    assert c.get(f"{url}/t/{t.id}").status_code == 200
    with SessionLocal() as db:
        ws_id = db.get(Project, pid).workspace_id
        # nothing in the access or activity logs, whose rows can't be deleted for a year
        assert not db.scalars(select(TranscriptView).where(TranscriptView.workspace_id == ws_id)).all()
        assert demo_mode.cleanup(db, timedelta(hours=1)) == 0  # too young
        assert demo_mode.cleanup(db, timedelta(0)) >= 1
        assert db.get(Workspace, ws_id) is None
        assert not db.scalars(select(User).where(User.email.like("%@demo.invalid"))).all()
        assert not db.scalars(select(AuditEvent).where(AuditEvent.workspace_id == ws_id)).all()
        assert db.scalars(select(User).where(User.email == MAIN_EMAIL)).first() is not None  # real accounts stay
    assert c.get(url, follow_redirects=False).status_code == 303  # the session went with the account


def test_start_limits(demo, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo_starts_per_hour", 1)
    start(demo())
    r = demo().post("/demo/start")
    assert r.status_code == 429 and "Try again later" in r.text
    monkeypatch.setattr(get_settings(), "demo_starts_per_hour", 100)
    with SessionLocal() as db:
        monkeypatch.setattr(get_settings(), "demo_max_active", demo_mode.active_count(db))
    assert demo().post("/demo/start").status_code == 503


def test_start_limit_ignores_made_up_forwarded_addresses(demo, monkeypatch):
    """QC M2: a visitor-written X-Forwarded-For must not give a fresh allowance."""
    s = get_settings()
    monkeypatch.setattr(s, "demo_starts_per_hour", 2)
    monkeypatch.setattr(s, "client_ip_header", "X-Real-IP")
    real = {"X-Real-IP": "203.0.113.9"}
    for n in range(2):
        start(demo(), headers={**real, "X-Forwarded-For": f"198.51.100.{n}"})
    r = demo().post("/demo/start", headers={**real, "X-Forwarded-For": "198.51.100.77"})
    assert r.status_code == 429
    start(demo(), headers={"X-Real-IP": "203.0.113.10"})  # someone else still can


def test_client_ip_header_takes_the_proxys_entry(monkeypatch):
    from starlette.requests import Request
    from app import auth

    def req(headers, host="10.0.0.1"):
        return Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                        "client": (host, 1234)})
    s = get_settings()
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    monkeypatch.setattr(s, "client_ip_header", "auto")
    assert auth.client_ip(req({"X-Real-IP": "1.2.3.4"})) == "10.0.0.1"  # off outside Railway
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "x")
    assert auth.client_ip(req({"X-Real-IP": "1.2.3.4"})) == "1.2.3.4"  # Railway's edge sets it
    monkeypatch.setattr(s, "client_ip_header", "none")
    assert auth.client_ip(req({"X-Real-IP": "1.2.3.4"})) == "10.0.0.1"
    monkeypatch.setattr(s, "client_ip_header", "X-Forwarded-For")
    assert auth.client_ip(req({"X-Forwarded-For": "6.6.6.6, 1.2.3.4"})) == "1.2.3.4"  # right-most = proxy's
    assert auth.client_ip(req({})) == "10.0.0.1"


def test_start_limiter_groups_ipv6_and_caps_everyone(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "demo_starts_per_hour", 1)
    monkeypatch.setattr(s, "demo_starts_per_minute", 3)
    lim = demo_mode.StartLimiter()
    assert lim.allow("2001:db8:1:2::1")
    assert not lim.allow("2001:db8:1:2:ffff::9")  # same /64
    assert lim.allow("2001:db8:1:3::1")
    assert lim.allow("::ffff:192.0.2.1") and not lim.allow("192.0.2.1")  # mapped IPv4 is the same address
    assert not lim.allow("192.0.2.200")  # three starts this minute from everyone
    assert not lim.allow("not-an-address")


def test_one_ipv6_allocation_cannot_fill_the_demo(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "demo_starts_per_hour", 2)
    monkeypatch.setattr(s, "demo_starts_per_minute", 1000)
    lim = demo_mode.StartLimiter()
    # one /56 is 256 /64s: rotating through them stops at 4 x the per-/64 allowance for the whole /48
    allowed = sum(lim.allow(f"2001:db8:7:{i:x}00::1") for i in range(256))
    assert allowed == 8
    assert lim.allow("2001:db8:8::1")  # another /48 is someone else


def test_demo_entry_title_and_start_here_guide(demo):
    c = demo()
    page = c.get("/login")
    assert "<title>Try Vaundro: interactive demo</title>" in page.text and 'property="og:title"' in page.text
    url = start(c)
    p = c.get(url)
    assert 'aria-label="Start here"' in p.text and "Four things to try in this demo." in p.text
    first = re.search(r'Open <a href="(/p/[^"]+/t/[^"]+)">([^<]+)</a>', p.text)
    assert first and c.get(first.group(1)).status_code == 200
    t = c.get(first.group(1))
    assert 'class="view-switch"' in t.text and 'data-view="transcript"' in t.text


def test_plain_login_title_unchanged(client):
    with TestClient(client.app, headers=ORIGIN) as visitor:  # signed out; `client` stays signed in
        assert "<title>Log in · Vaundro</title>" in visitor.get("/login").text


def test_server_log_has_no_visitor_addresses_or_search_words(monkeypatch, caplog):
    # QC M1: uvicorn's access log had the visitor's IP and full URLs (search words) in demo mode.
    import logging
    access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access, "filters", [])
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    monkeypatch.setattr(demo_mode, "_thread", object())  # no cleanup thread in this test
    demo_mode.start_background()
    demo_mode.start_background()  # twice: still one filter
    assert len(access.filters) == 1
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        access.info('%s - "%s %s HTTP/%s" %d', "203.0.113.9:0", "GET", "/p/abc/search?q=pricing+anger", "1.1", 200)
        access.info("unexpected %s", "203.0.113.9")
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"]
    assert lines == ['- - "GET /p/abc/search HTTP/1.1" 200']


def test_server_log_untouched_without_demo(monkeypatch):
    import logging
    access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access, "filters", [])
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    demo_mode.start_background()
    assert access.filters == []


def test_members_page_has_no_blocked_forms_and_ttl_wording(demo, monkeypatch):
    # QC L3: the role dropdown + Change posted to a blocked route. C1: "deleted 1 hours after".
    monkeypatch.setattr(get_settings(), "demo_ttl_hours", 1)
    c = demo()
    url = start(c)
    with SessionLocal() as db:
        slug = db.get(Workspace, db.get(Project, url.rsplit("/", 1)[1]).workspace_id).slug
    page = c.get(f"/w/{slug}/members").text
    for route in re.findall(r'action="([^"]+)"', page):
        assert not demo_mode.blocked("POST", route), route
    assert "/role" not in page and "<select" not in page
    assert "deleted 1 hour after you opened it" in c.get(url).text
    assert "1 hours" not in c.get(f"/w/{slug}/settings").text + c.get("/account").text

"""Launch counts (app/usage.py): off by default, only daily totals, never content."""
import base64
import json
import re

import pytest
from sqlalchemy import text

from app import usage
from app.config import get_settings
from app.db import SessionLocal
from tests.test_demo_mode import demo, start  # noqa: F401 (fixture)


def counts() -> dict[str, tuple[int, int]]:
    with SessionLocal() as db:
        rows = db.execute(text("SELECT event, sum(total), sum(firsts) FROM usage_counts GROUP BY event")).all()
    return {r[0]: (int(r[1]), int(r[2])) for r in rows}


def all_stored_text() -> str:
    """Every value in both usage tables, as one string, to look for leaks."""
    with SessionLocal() as db:
        a = db.execute(text("SELECT * FROM usage_counts")).all()
        b = db.execute(text("SELECT * FROM usage_seen")).all()
    return json.dumps([list(map(str, r)) for r in a + b])


@pytest.fixture
def counting(demo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "usage_counts", True)
    with SessionLocal() as db:
        db.execute(text("DELETE FROM usage_counts"))
        db.execute(text("DELETE FROM usage_seen"))
        db.commit()
    return demo


def test_off_by_default(client):
    assert not usage.enabled()
    assert client.post("/e", content="home_visit").status_code == 404
    assert client.get("/usage").status_code == 404


def test_needs_demo_mode(client, monkeypatch):
    """USAGE_COUNTS alone does nothing: a self-hosted install never counts."""
    monkeypatch.setattr(get_settings(), "usage_counts", True)
    assert not usage.enabled()
    assert client.post("/e", content="home_visit").status_code == 404


def test_demo_funnel_counts_firsts_once(counting):
    c = counting()
    url = start(c)
    pid = url.rsplit("/", 1)[1]
    t_ids = re.findall(rf'href="/p/{pid}/t/([0-9a-f-]{{36}})', c.get(url).text)
    assert t_ids
    c.get(f"/p/{pid}/t/{t_ids[0]}")
    c.get(f"/p/{pid}/t/{t_ids[0]}")
    c.get(f"/p/{pid}/t/{t_ids[0]}?src=cite")
    c.get(f"{url}/search", params={"q": "secret search words"})
    c.get(f"{url}/search", params={"q": ""})  # an empty search isn't a search
    r = c.post(f"/p/{pid}/t/{t_ids[0]}/highlights", json={"start": 0, "end": 10, "new_tags": ["Mine"]})
    assert r.status_code == 201
    c.post(f"{url}/ai/ask", data={"question": "Why did customers cancel?", "via": "sample"})
    c.post(f"{url}/ai/ask", data={"question": "my own typed question"})
    got = counts()
    assert got["demo_created"] == (1, 1)
    assert got["transcript_opened"] == (3, 1)  # three opens, one demo copy
    assert got["citation_opened"] == (1, 1)
    assert got["search"] == (1, 1)
    assert got["highlight_saved"] == (1, 1) and got["tag_applied"] == (1, 1)
    assert got["sample_question"] == (1, 1)  # the typed question isn't counted
    stored = all_stored_text()
    assert "secret" not in stored and "typed" not in stored and "Mine" not in stored

    # A second visitor adds to the totals and to the firsts.
    c2 = counting()
    url2 = start(c2)
    pid2 = url2.rsplit("/", 1)[1]
    t2 = re.findall(rf'href="/p/{pid2}/t/([0-9a-f-]{{36}})', c2.get(url2).text)[0]
    c2.get(f"/p/{pid2}/t/{t2}")
    assert counts()["transcript_opened"] == (4, 2)


def test_seen_marks_go_with_the_demo_copy(counting):
    from datetime import timedelta
    from app import demo_mode
    c = counting()
    start(c)
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM usage_seen")).scalar_one() >= 1
        demo_mode.cleanup(db, timedelta(0))
        assert db.execute(text("SELECT count(*) FROM usage_seen")).scalar_one() == 0
    assert counts()["demo_created"] == (1, 1)  # the daily total stays


def test_site_beacon_takes_only_known_names(counting, client):
    for body in ["home_visit", "demo_cta", "home_visit", "github_click", "install_guide", "waitlist_sent"]:
        assert client.post("/e", content=body, headers={"content-type": "text/plain", "origin": "https://vaundro.com"}).status_code == 204
    # Unknown names, demo-only names and anything longer are ignored, but still answer 204.
    for body in ["someone@example.com", "transcript_opened", "home_visit" * 20, ""]:
        assert client.post("/e", content=body, headers={"origin": "https://elsewhere.example"}).status_code == 204
    got = counts()
    assert got["home_visit"] == (2, 0) and got["demo_cta"] == (1, 0)
    assert set(got) == {"home_visit", "demo_cta", "github_click", "install_guide", "waitlist_sent"}
    assert "example" not in all_stored_text()


def test_site_beacon_ignores_a_closed_page(counting):
    import asyncio

    from starlette.requests import ClientDisconnect

    from app import usage_web

    class Gone:
        async def body(self):
            raise ClientDisconnect

    assert asyncio.run(usage_web.beacon(Gone())).status_code == 204
    assert counts() == {}


def test_site_daily_cap(counting, client, monkeypatch):
    monkeypatch.setattr(usage, "SITE_DAILY_CAP", 3)
    for _ in range(5):
        client.post("/e", content="demo_cta")
    assert counts()["demo_cta"] == (3, 0)


def test_one_visitor_counts_only_so_often(counting, client, monkeypatch):
    from app import usage_web
    monkeypatch.setattr(usage_web.visitors, "limit", 3)
    for _ in range(5):
        client.post("/e", content="demo_cta")
    assert counts()["demo_cta"] == (3, 0)  # a script at one address stops counting; others still count


def test_usage_password_guesses_are_limited(counting, client, monkeypatch):
    from app import usage_web
    monkeypatch.setattr(get_settings(), "usage_view_password", "long view password")
    monkeypatch.setattr(usage_web.usage_tries, "limit", 3)
    bad = base64.b64encode(b"x:wrong").decode()
    for _ in range(3):
        assert client.get("/usage", headers={"authorization": f"Basic {bad}"}).status_code == 401
    good = base64.b64encode(b"me:long view password").decode()
    assert client.get("/usage", headers={"authorization": f"Basic {good}"}).status_code == 429


def test_usage_page_needs_its_password(counting, client, monkeypatch):
    assert client.get("/usage").status_code == 404  # no password set: no page
    monkeypatch.setattr(get_settings(), "usage_view_password", "long view password")
    r = client.get("/usage")
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    bad = base64.b64encode(b"x:wrong").decode()
    assert client.get("/usage", headers={"authorization": f"Basic {bad}"}).status_code == 401
    client.post("/e", content="home_visit")
    good = base64.b64encode(b"me:long view password").decode()
    r = client.get("/usage", headers={"authorization": f"Basic {good}"})
    assert r.status_code == 200 and "Homepage visited" in r.text and "noindex" in r.text


def test_prune_keeps_recent_days(counting):
    with SessionLocal() as db:
        db.execute(text("INSERT INTO usage_counts (day, event, total) VALUES "
                        "(CURRENT_DATE - 500, 'search', 1), (CURRENT_DATE - 10, 'search', 1)"))
        assert usage.prune(db) == 1
        db.commit()


def test_start_page_says_what_is_counted(counting):
    assert "never recorded" in counting().get("/").text

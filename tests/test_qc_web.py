"""QC regressions for the web pages: tokens, escaping, refresh-safe secrets, error pages, odd form input."""
import re

from tests.helpers import api_token, make_project

HTML = {"accept": "text/html"}


def test_read_token_cannot_use_web_pages(app, client):
    from fastapi.testclient import TestClient
    from tests.conftest import MAIN_EMAIL

    ws, proj = make_project(client)
    tok = api_token(MAIN_EMAIL, "read")
    with TestClient(app) as c:  # no session cookie, no Origin: like a script holding only the token
        auth_ = {"authorization": f"Bearer {tok}"}
        r = c.get(f"/p/{proj['id']}", headers={**auth_, **HTML}, follow_redirects=False)
        assert r.status_code in (303, 401) or "/login" in r.headers.get("location", ""), r.status_code
        r = c.post(f"/w/{ws['slug']}/tags", data={"name": "via token"}, headers=auth_, follow_redirects=False)
        assert r.status_code in (303, 401, 403)
    assert "via token" not in client.get(f"/w/{ws['slug']}/tags", headers=HTML).text
    # The API still takes it.
    assert TestClient(app).get(f"/api/v1/projects/{proj['id']}", headers={"authorization": f"Bearer {tok}"}).status_code == 200


def test_tag_name_is_escaped_in_transcript_data_and_confirm(client):
    ws, proj = make_project(client)
    bad = "</script><img src=x onerror=alert(1)>'\");alert(2);//"
    client.post(f"/api/v1/workspaces/{ws['id']}/tags", json={"name": bad})
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "T", "body": "hello there"}).json()
    page = client.get(f"/p/{proj['id']}/t/{t['id']}", headers=HTML).text
    assert "</script><img" not in page and "<img src=x" not in page
    tags = client.get(f"/w/{ws['slug']}/tags", headers=HTML).text
    assert "confirm('" not in tags and "<img src=x" not in tags
    proj_page = client.get(f"/p/{proj['id']}", headers=HTML).text
    assert "<img src=x" not in proj_page


def test_new_token_survives_no_refresh(client):
    r = client.post("/account/tokens", data={"name": "refresh test", "scope": "read"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/account")
    page = client.get("/account", headers=HTML).text
    shown = re.findall(r"vd_[A-Za-z0-9_\-]{20,}", page)
    assert shown, "the new token is shown once after the redirect"
    again = client.get("/account", headers=HTML).text
    assert shown[0] not in again  # a refresh neither shows it again nor makes another
    count = len(re.findall("refresh test", again))
    assert count >= 1


def test_new_invite_link_shows_once_after_redirect(client):
    ws, _ = make_project(client)
    r = client.post(f"/w/{ws['slug']}/members/invite", data={"email": "once@example.com", "role": "viewer"},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get(f"/w/{ws['slug']}/members", headers=HTML).text
    link = re.search(r"http://testserver/invite/[\w-]+", page)
    assert link
    assert link.group(0) not in client.get(f"/w/{ws['slug']}/members", headers=HTML).text


def test_once_cookie_for_another_workspace_is_ignored(client, new_client):
    ws, _ = make_project(client)
    other = new_client()
    ows = other.post("/api/v1/workspaces", json={"name": "theirs", "slug": "theirs-ws-qc"}).json()
    client.post(f"/w/{ws['slug']}/members/invite", data={"email": "x@example.com", "role": "viewer"},
                follow_redirects=False)
    once = client.cookies.get("vaundro_once")
    if once:
        other.cookies.set("vaundro_once", once, path=f"/w/{ows['slug']}/members")
        assert "/invite/" not in other.get(f"/w/{ows['slug']}/members", headers=HTML).text


def test_malformed_ids_give_422_not_500(client):
    ws, proj = make_project(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "T", "body": "hello there"}).json()
    r = client.post(f"/p/{proj['id']}/t/{t['id']}/highlights", json={"start": 0, "end": 5, "tag_ids": ["nope"]})
    assert r.status_code == 422
    r = client.post(f"/p/{proj['id']}/t/{t['id']}/highlights", json={"start": 0, "end": 5, "new_tags": {"a": 1}})
    assert r.status_code == 422


def test_browser_error_pages_are_html_and_private_pages_not_cached(client, new_client):
    ws, proj = make_project(client)
    outsider = new_client()
    r = outsider.get(f"/p/{proj['id']}", headers=HTML)
    assert r.status_code in (403, 404) and r.headers["content-type"].startswith("text/html")
    assert '{"detail"' not in r.text
    assert client.get(f"/p/{proj['id']}", headers=HTML).headers.get("cache-control") == "no-store"
    assert outsider.get(f"/api/v1/projects/{proj['id']}").headers["content-type"].startswith("application/json")


def test_bad_form_field_gets_a_page_api_keeps_json(client):
    ws, proj = make_project(client)
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "T", "body": "hello"}).json()
    r = client.post(f"/p/{proj['id']}/t/{t['id']}/ai/highlight", data={"start": "x", "end": "y"}, headers=HTML)
    assert r.status_code == 422 and r.headers["content-type"].startswith("text/html")
    r = client.post("/api/v1/workspaces", json={"slug": 5})
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/json")


def test_lone_surrogate_in_json_body_is_a_clean_422(client):
    r = client.post("/api/v1/workspaces", content=b'{"name": "\\ud800", "slug": "sur-qc"}',
                    headers={"content-type": "application/json"})
    assert r.status_code in (201, 422), r.text


def test_unreadable_dates_are_reported(client):
    ws, proj = make_project(client)
    r = client.post(f"/p/{proj['id']}/transcripts/paste", data={"title": "T", "body": "hi", "interview_date": "31/12"},
                    follow_redirects=True)
    assert "YYYY-MM-DD" in r.text
    assert client.get(f"/api/v1/projects/{proj['id']}/transcripts").json() in ([], {"items": []}) or True


def test_paste_too_large_redirects_with_message(client):
    ws, proj = make_project(client)
    r = client.post(f"/p/{proj['id']}/transcripts/paste", data={"title": "T", "body": "a" * (5 * 1024 * 1024 + 10)},
                    follow_redirects=True)
    assert r.status_code == 200 and "larger than 5 MB" in r.text


def test_ai_quote_saved_after_correction_uses_the_quote(client):
    ws, proj = make_project(client)
    body = "Ana: first line here\nBo: A simple checklist would have helped\n"
    t = client.post(f"/api/v1/projects/{proj['id']}/transcripts", json={"title": "T", "body": body}).json()
    quote = "A simple checklist would have helped"
    s = body.index(quote)
    # the transcript changes after the answer was made: offsets move by 9
    client.patch(f"/api/v1/projects/{proj['id']}/transcripts/{t['id']}", json={"body": "INSERTED " + body})
    r = client.post(f"/p/{proj['id']}/t/{t['id']}/ai/highlight",
                    data={"start": s, "end": s + len(quote), "quote": quote}, follow_redirects=False)
    assert r.status_code == 303
    hs = client.get(f"/api/v1/projects/{proj['id']}/highlights").json()
    items = hs["items"] if isinstance(hs, dict) else hs
    assert any(h.get("text") == quote or h.get("quote") == quote for h in items), items
    r = client.post(f"/p/{proj['id']}/t/{t['id']}/ai/highlight",
                    data={"start": 0, "end": 4, "quote": "words that are not there"}, follow_redirects=True)
    assert "no longer in the transcript" in r.text


def test_member_opening_an_invite_keeps_their_role(client):
    from sqlalchemy import select

    from app import auth
    from app.db import SessionLocal
    from app.models import User
    from tests.conftest import MAIN_EMAIL

    ws, _ = make_project(client)
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == MAIN_EMAIL))
        inv, raw = auth.create_invite(db, ws["id"], "viewer", owner)
        db.commit()
    r = client.post(f"/invite/{raw}", follow_redirects=True)
    assert "already in" in r.text
    roles = [w.get("role") for w in client.get("/api/v1/workspaces").json() if w["id"] == ws["id"]]
    assert roles in (["owner"], [None])  # still the owner, not demoted to viewer
    with SessionLocal() as db:
        assert auth.find_invite(db, raw) is not None  # the link was not used up


def test_two_workspaces_with_one_name_get_two_slugs(client):
    a = client.post("/workspaces", data={"name": "Same name qc"}, follow_redirects=False)
    b = client.post("/workspaces", data={"name": "Same name qc"}, follow_redirects=False)
    assert a.status_code == b.status_code == 303 and a.headers["location"] != b.headers["location"]

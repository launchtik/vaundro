"""Security hardening: response headers, every route refusing visitors who aren't signed in, reset links
that die when the password changes, and the limit on new accounts from one address."""
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app import mail, web_auth
from app.config import get_settings
from app.main import CSP
from tests.conftest import ORIGIN
from tests.helpers import signed_in_client

# Pages and endpoints that answer visitors who aren't signed in. Anything else that answers 2xx without a
# session is a hole. Add a route here only when it is meant to be public.
PUBLIC = {
    ("GET", "/login"), ("GET", "/login/code"), ("GET", "/setup"), ("GET", "/signup"), ("GET", "/forgot"),
    ("GET", "/reset/{token}"), ("GET", "/invite/{token}"), ("GET", "/confirm-email/{token}"),
    ("GET", "/healthz"), ("GET", "/healthz/backup"), ("GET", "/healthz/meaning"), ("GET", "/healthz/railway-audit"),
    ("GET", "/openapi.json"), ("GET", "/docs"), ("GET", "/docs/oauth2-redirect"), ("GET", "/redoc"),
    ("GET", "/portal/login"),  # client portals sign-in (step 78)
    ("GET", "/help"),  # error explanations, readable when you can't sign in (docs/support.md)
}


def _walk(routes):
    for r in routes:
        if hasattr(r, "effective_route_contexts"):  # FastAPI 0.16x keeps included routers as branches
            yield from r.effective_route_contexts()
        elif hasattr(r, "routes") and not hasattr(r, "app"):
            yield from _walk(r.routes)
        else:
            yield r


def _fill(path: str) -> str:
    return re.sub(r"\{([^}:]+)(:[^}]+)?\}",
                  lambda m: str(uuid.uuid4()) if m.group(1).endswith("id") else "probe-value", path)


def test_headers(client):
    r = TestClient(client.app).get("/login")
    h = r.headers
    assert h["content-security-policy"] == CSP
    for part in ("default-src 'self'", "script-src 'self'", "frame-ancestors 'none'", "object-src 'none'",
                 "base-uri 'self'", "form-action 'self'"):
        assert part in CSP
    assert "unsafe-eval" not in CSP and "script-src 'self' 'unsafe-inline'" not in CSP
    assert "camera=()" in h["permissions-policy"] and "microphone=()" in h["permissions-policy"]
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff"
    assert h["cache-control"] == "no-store"


def test_pages_have_no_inline_scripts(client):
    """The CSP allows scripts only from /static, so a page with an inline script would silently break."""
    from pathlib import Path
    for f in Path("app/templates").glob("*.html"):
        text = f.read_text()
        for tag in re.findall(r"<script\b[^>]*>", text):
            assert "src=" in tag or 'type="application/json"' in tag, f"{f.name}: {tag}"
        assert not re.search(r'\son[a-z]+="', text), f"{f.name} has an inline event handler"
        assert "javascript:" not in text, f.name


def test_every_route_needs_sign_in(app, client):
    anon = TestClient(app, headers=ORIGIN)
    seen, opened, broken = 0, set(), []
    for r in _walk(app.routes):
        path = getattr(r, "path", None)
        if not path or path.startswith("/static"):
            continue
        for method in sorted(getattr(r, "methods", None) or ()):
            if method in ("HEAD", "OPTIONS"):
                continue
            seen += 1
            resp = anon.request(method, _fill(path), follow_redirects=False)
            if resp.status_code >= 500:
                broken.append((method, path, resp.status_code))
            elif 200 <= resp.status_code < 300:
                opened.add((method, path))
            elif resp.status_code in (302, 303, 307):
                assert resp.headers["location"].startswith(("/login", "/setup", "/portal/login")), (method, path, resp.headers)
    assert seen > 100  # the walk found the app's routes, not only the docs pages
    assert not broken
    assert opened <= PUBLIC, sorted(opened - PUBLIC)


def test_password_change_ends_reset_links(app, client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "base_url", "http://testserver")
    monkeypatch.setattr(s, "mail_backend", "memory")
    for t in (web_auth.link_throttle, web_auth.link_ip_throttle):
        t._fails.clear()
    mail.outbox.clear()
    c = signed_in_client(app)
    anon = TestClient(app, headers=ORIGIN)
    anon.post("/forgot", data={"email": c.email})
    link = re.search(r"http://testserver(/reset/[\w-]+)", mail.outbox[-1].body).group(1)
    assert anon.get(link).status_code == 200
    r = c.post("/account/password", data={"current": "another long password", "new": "a brand new password"},
               follow_redirects=False)
    assert r.status_code == 303
    assert anon.get(link).status_code == 404
    assert anon.post(link, data={"password": "attacker chosen pass"}).status_code == 404
    mail.outbox.clear()
    c.close()


def test_new_accounts_per_address_are_limited(app, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    monkeypatch.setattr(web_auth.signup_throttle, "limit", 2)
    anon = TestClient(app, headers=ORIGIN)
    for i in range(2):
        r = anon.post("/signup", data={"email": f"burst{i}-{uuid.uuid4().hex[:6]}@example.com", "name": "B",
                                       "password": "another long password", "agree_terms": "1"},
                      follow_redirects=False)
        assert r.status_code == 303, r.text
        anon.cookies.clear()
    r = anon.post("/signup", data={"email": f"burst-x-{uuid.uuid4().hex[:6]}@example.com", "name": "B",
                                   "password": "another long password", "agree_terms": "1"})
    assert r.status_code == 400 and "Too many new accounts" in r.text
    # a typo in the form doesn't count
    web_auth.signup_throttle._fails.clear()
    for _ in range(3):
        assert anon.post("/signup", data={"email": "not-an-email", "password": "x"}).status_code == 400
    assert not web_auth.signup_throttle.blocked("ip:testclient")


def test_outsiders_get_nothing_from_another_workspace(app, client):
    """Someone signed in but not a member: every route that names another team's workspace, project,
    interview, highlight or tag refuses them, with a real id or slug in the path."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Highlight, Tag, Transcript
    from tests.helpers import load_sample_set

    ws, proj = load_sample_set(client, "Outsider probe")
    with SessionLocal() as db:
        real = {
            "slug": ws["slug"], "workspace_id": ws["id"], "project_id": proj["id"],
            "transcript_id": str(db.scalar(select(Transcript.id).where(Transcript.project_id == proj["id"]))),
            "highlight_id": str(db.scalar(select(Highlight.id).where(Highlight.project_id == proj["id"]))),
            "tag_id": str(db.scalar(select(Tag.id).where(Tag.workspace_id == ws["id"]))),
        }
    assert "None" not in real.values()
    outsider = signed_in_client(app)
    leaks, broken, checked = [], [], 0
    for r in _walk(app.routes):
        path = getattr(r, "path", None)
        if not path or not any(f"{{{k}}}" in path for k in real):
            continue
        url = re.sub(r"\{([^}:]+)(:[^}]+)?\}",
                     lambda m: real.get(m.group(1)) or (str(uuid.uuid4()) if m.group(1).endswith("id") else "x"),
                     path)
        for method in sorted(getattr(r, "methods", None) or ()):
            if method in ("HEAD", "OPTIONS"):
                continue
            checked += 1
            resp = outsider.request(method, url, follow_redirects=False)
            if resp.status_code >= 500:
                broken.append((method, path, resp.status_code))
            elif 200 <= resp.status_code < 300:
                leaks.append((method, path, resp.status_code))
            elif resp.status_code in (302, 303, 307):  # a redirect after a post could hide a change
                leaks.append((method, path, resp.headers["location"]))
    assert checked > 80
    assert not broken
    assert not leaks
    # nothing the outsider sent changed the owner's project
    assert client.get(f"/api/v1/projects/{proj['id']}").status_code == 200
    outsider.close()

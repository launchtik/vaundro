"""The browser layer of the journey tests: the same app, served on a real port and driven by Chromium.

These tests skip unless Playwright and its Chromium are installed, so the main test run is
unchanged. The "browser" workflow (.github/workflows/browser.yml) installs both and runs them:

    pip install ".[dev,browser]" && playwright install --with-deps chromium
    pytest tests/browser

By default the server runs in this process, on a free local port, against the same test database as the
TestClient journeys in tests/test_journeys.py. Settings changed with monkeypatch (sign-up on,
mail kept in memory) therefore reach the server too.
"""
import os
import re
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx
import pytest

from tests.conftest import MAIN_EMAIL, MAIN_PASSWORD

try:
    from playwright import sync_api as playwright_api
except ImportError:  # the main test run: no browser layer installed, so nothing here is collected
    playwright_api = None
    collect_ignore_glob = ["test_*.py"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def live_url(request):
    url = os.environ.get("VAUNDRO_E2E_BASE_URL")
    if not url:
        return request.getfixturevalue("local_server")
    url = url.rstrip("/")
    parsed = urlsplit(url)
    local_http = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")
    if (not parsed.hostname or parsed.username is not None or parsed.path or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not local_http)):
        pytest.fail("VAUNDRO_E2E_BASE_URL must be an HTTPS origin or local test server")
    return url


@pytest.fixture(scope="session")
def local_server(app, client):
    """The app on http://127.0.0.1:<port>. The `client` fixture has already made the first account."""
    import uvicorn

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started:
        if time.time() > deadline or not thread.is_alive():
            pytest.fail("the test server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


# Close Playwright’s event loop before non-browser tests call asyncio.run().
@pytest.fixture(scope="module")
def chromium():
    with playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # browser binary missing: `playwright install chromium` was not run
            why = f"Chromium could not start ({str(e).splitlines()[0]})"
            if os.environ.get("VAUNDRO_BROWSER_REQUIRED"):  # the browser workflow: a skip would hide a broken set-up
                pytest.fail(why)
            pytest.skip(why)
        yield browser
        browser.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    setattr(item, f"rep_{report.when}", report)
    return report


@pytest.fixture
def new_page(chromium, live_url, request):
    """Factory: a page in its own browser context (its own cookies), as a separate person would have.

    When the test fails, each context's trace (screens, clicks, network) is saved under
    test-results/; open one with `playwright show-trace <file>`.
    """
    contexts = []

    def make():
        ctx = chromium.new_context(base_url=live_url)
        ctx.set_default_timeout(10_000)
        if not os.environ.get("VAUNDRO_E2E_BASE_URL"):  # remote traces would contain credentials
            ctx.tracing.start(screenshots=True, snapshots=True)
        contexts.append(ctx)
        return ctx.new_page()

    yield make
    failed = getattr(request.node, "rep_call", None) is not None and request.node.rep_call.failed
    for i, ctx in enumerate(contexts):
        if not os.environ.get("VAUNDRO_E2E_BASE_URL"):
            ctx.tracing.stop(path=f"test-results/{request.node.name}-{i}.zip" if failed else None)
        ctx.close()


@pytest.fixture
def live_settings(live_url, monkeypatch):
    """Emailed links point at the live server, and mail is kept in memory."""
    from app import mail, web_auth
    from app.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "base_url", live_url)
    monkeypatch.setattr(s, "mail_backend", "memory")
    for t in (web_auth.link_throttle, web_auth.link_ip_throttle):
        t._fails.clear()
    mail.outbox.clear()
    yield s
    mail.outbox.clear()


def local_only(reason):
    return pytest.mark.skipif(bool(os.environ.get("VAUNDRO_E2E_BASE_URL")), reason=f"Remote mode: {reason}")


def log_in(page, email=MAIN_EMAIL, password=MAIN_PASSWORD):
    page.goto("/login?with=email")  # where Google, Apple or GitHub sign-in is set up, the form is one click in
    if os.environ.get("VAUNDRO_E2E_BASE_URL") and page.url != os.environ["VAUNDRO_E2E_BASE_URL"].rstrip("/") + "/login?with=email":
        pytest.fail("Unexpected redirect before staging sign-in")
    form = page.locator('form[action="/login"]')
    form.locator('input[name="email"]').fill(email)
    form.locator('input[name="password"]').fill(password)
    form.locator("button").click()
    playwright_api.expect(page).not_to_have_url(re.compile(r"/login"))


@contextmanager
def remote_project(client):
    workspaces = client.get("/api/v1/workspaces").raise_for_status().json()
    if len(workspaces) != 1 or workspaces[0]["slug"] != "staging-e2e":
        pytest.fail("The test account must belong only to the staging-e2e workspace")
    wid = workspaces[0]["id"]
    name = f"Browser journey {uuid.uuid4().hex}"
    response = client.post(f"/api/v1/workspaces/{wid}/projects", json={"name": name})
    assert response.status_code == 201
    project = response.json()
    assert project["workspace_id"] == wid and project["name"] == name
    pid = project["id"]
    try:
        yield pid
    finally:
        assert client.delete(f"/api/v1/projects/{pid}").status_code == 204


@pytest.fixture
def browser_project(request, new_page, live_url):
    """A signed-in page and API client working in the same fresh project."""
    page = new_page()
    if not os.environ.get("VAUNDRO_E2E_BASE_URL"):
        from tests.test_journeys import new_project

        client = request.getfixturevalue("client")
        _, pid = new_project(client, "Browser", "Billing study")
        log_in(page)
        yield page, client, pid
        return

    if not os.environ.get("VAUNDRO_E2E_EMAIL") or not os.environ.get("VAUNDRO_E2E_PASSWORD"):
        pytest.fail("Set VAUNDRO_E2E_EMAIL and VAUNDRO_E2E_PASSWORD for remote mode")
    log_in(page, os.environ["VAUNDRO_E2E_EMAIL"], os.environ["VAUNDRO_E2E_PASSWORD"])
    landed = urlsplit(page.url).path  # TEMP diagnostic
    cookies = {c["name"]: c["value"] for c in page.context.cookies(live_url)}
    with httpx.Client(base_url=live_url, headers={"Origin": live_url}, cookies=cookies) as client:
        with remote_project(client) as pid:
            r = client.get(f"/p/{pid}")
            page.goto(f"/p/{pid}")
            print(f"DIAG after log_in: {landed}; /p page: {urlsplit(page.url).path}; httpx: {r.status_code} {r.headers.get('location')}")
            pytest.fail(f"DIAG after log_in: {landed}; /p page: {urlsplit(page.url).path}; httpx: {r.status_code} {r.headers.get('location')}")
            yield page, client, pid

"""The browser layer of the journey tests: the same app, served on a real port and driven by Chromium.

These tests skip unless Playwright and its Chromium are installed, so the main test run is
unchanged. The "browser" workflow (.github/workflows/browser.yml) installs both and runs them:

    pip install ".[dev,browser]" && playwright install --with-deps chromium
    pytest tests/browser

The server runs in this process, on a free local port, against the same test database as the
TestClient journeys in tests/test_journeys.py. Settings changed with monkeypatch (sign-up on,
mail kept in memory) therefore reach the server too.
"""
import os
import socket
import threading
import time

import pytest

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
def live_url(app, client):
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


@pytest.fixture(scope="session")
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
        ctx.tracing.start(screenshots=True, snapshots=True)
        contexts.append(ctx)
        return ctx.new_page()

    yield make
    failed = getattr(request.node, "rep_call", None) is not None and request.node.rep_call.failed
    for i, ctx in enumerate(contexts):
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

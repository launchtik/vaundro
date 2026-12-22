"""The website's free tools in a real browser: the Dovetail converter turns a file into a download without a
network request, and both pages load without script errors at desktop and phone widths."""
import functools
import http.server
import threading
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[2] / "site"


@pytest.fixture(scope="module")
def site_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.mark.parametrize("width", [1280, 390])
def test_converter_makes_a_download_without_uploading(chromium, site_url, tmp_path, width):
    page = chromium.new_page(viewport={"width": width, "height": 900}, accept_downloads=True)
    errors, posts = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: r.method != "GET" and posts.append(r.url))
    page.goto(f"{site_url}/dovetail-export-converter.html")
    src = tmp_path / "export.csv"
    src.write_text('Highlight,Tags,Note title\n"Export took three tries",Export; Navigation,Interview 3\n')
    page.set_input_files("#conv-file", str(src))
    page.click("#conv button[type=submit]")
    page.wait_for_selector("#conv-result:not([hidden])")
    assert "1 highlight, 2 tags." in page.inner_text("#conv-summary")
    with page.expect_download() as d:
        page.click("#conv-download")
    out = Path(d.value.path()).read_text()
    assert out.startswith("Highlight,Title,Tags,Transcript,")
    assert "Export took three tries,,Export; Navigation,Interview 3" in out
    assert not [u for u in posts if "/e" not in u], posts  # only the page-view counter may send anything
    assert not errors
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_price_comparison_loads(chromium, site_url, width):
    page = chromium.new_page(viewport={"width": width, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{site_url}/research-repository-pricing.html")
    assert "22 December 2026" in page.inner_text(".vs-intro")
    assert page.locator(".price-table tbody tr").count() == 8
    assert not errors
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()

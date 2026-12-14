"""Take the product screenshots on vaundro.com from the real app (site/img/*.webp).

They come from a demo instance (DEMO_MODE=true), so every run starts from the same
sample workspace: examples/demo-workspace/01-larder-cancellations, with its prepared
AI answers. Nothing is drawn or edited by hand; the script only crops.

    DEMO_MODE=true DEMO_STARTS_PER_HOUR=100 uvicorn app.main:app --port 8000   # fresh, empty database
    pip install playwright pillow
    python scripts/site_screenshots.py http://localhost:8000 [path/to/chromium]

Each shot is saved in light and dark, at 1x and 2x width, plus a phone-width
version (-phone, at 2x) that the home page shows on small screens. Retake them whenever the
app's pages change (and update the alt text in site/index.html if what they show changes).
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
CHROMIUM = sys.argv[2] if len(sys.argv) > 2 else None
OUT = Path(__file__).resolve().parent.parent / "site" / "img"
ARGS = ["--no-sandbox", "--headless=new", "--single-process", "--no-zygote"]


def save(png: bytes, name: str, scheme: str) -> None:
    img = Image.open(io.BytesIO(png)).convert("RGB")
    suffix = "" if scheme == "light" else "-dark"
    img.save(OUT / f"{name}{suffix}@2x.webp", "WEBP", quality=80, method=6)
    half = img.resize((img.width // 2, img.height // 2), Image.LANCZOS)
    half.save(OUT / f"{name}{suffix}.webp", "WEBP", quality=82, method=6)
    print(name, scheme, img.size)


def save_phone(png: bytes, name: str, scheme: str) -> None:
    img = Image.open(io.BytesIO(png)).convert("RGB")
    suffix = "" if scheme == "light" else "-dark"
    img.save(OUT / f"{name}-phone{suffix}.webp", "WEBP", quality=80, method=6)
    print(name, "phone", scheme, img.size)


def shoot(browser, scheme: str) -> None:
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=2, color_scheme=scheme)
    pg = ctx.new_page()
    pg.goto(BASE + "/login")
    pg.click("form button")  # "Start the demo": a fresh copy of the sample workspace
    pg.wait_for_load_state()
    pg.goto(BASE + "/?all=1")
    project = pg.get_by_role("link", name="Why customers cancel").first.get_attribute("href")

    # 0. The project: five interviews imported, with their tags
    pg.goto(BASE + project)
    close = pg.locator("aside.tour .sheet-close")
    if close.count() and close.first.is_visible():
        close.first.click()  # the demo's "start here" guide would cover the tags
    pg.wait_for_timeout(400)
    save(pg.screenshot(clip={"x": 0, "y": 0, "width": 1280, "height": 800}), "app-project", scheme)

    # 1. A transcript with its highlights and tags
    pg.goto(BASE + project)
    mina = pg.get_by_role("link", name="Mina Okafor, nurse on shifts").first.get_attribute("href")
    pg.goto(BASE + mina)
    pg.wait_for_timeout(400)
    save(pg.screenshot(clip={"x": 0, "y": 0, "width": 1280, "height": 800}), "app-transcript", scheme)

    # 2. Search across the interviews
    pg.set_viewport_size({"width": 1280, "height": 740})
    pg.goto(BASE + project + "/search?q=pause")
    pg.locator("main input[name=q]").first.blur()
    pg.wait_for_timeout(300)
    save(pg.screenshot(clip={"x": 0, "y": 0, "width": 1280, "height": 740}), "app-search", scheme)

    # 3. An AI answer with its cited quotes (a prepared answer in the demo)
    pg.set_viewport_size({"width": 1080, "height": 800})
    pg.goto(BASE + project + "/ai")
    answer = pg.locator("article.answer").filter(has_text="Would people have stayed").first
    # put the answer just under the sticky header, then crop with some room around it
    pg.evaluate("el => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 150)", answer.element_handle())
    pg.wait_for_timeout(300)
    box = answer.bounding_box()
    clip = {"x": box["x"] - 40, "y": box["y"] - 20, "width": box["width"] + 64, "height": box["height"] + 40}
    save(pg.screenshot(clip=clip), "app-answer", scheme)

    # The same three at phone width, for small screens
    pg.set_viewport_size({"width": 390, "height": 760})
    top = "() => window.scrollTo(0, document.querySelector('main h1').getBoundingClientRect().top + window.scrollY - 16)"
    pg.goto(BASE + project)
    pg.evaluate(top)
    pg.wait_for_timeout(300)
    save_phone(pg.screenshot(), "app-project", scheme)
    pg.goto(BASE + mina)
    pg.locator("button[data-view=highlights]").first.click()  # a phone shows the highlights as their own tab
    pg.evaluate(top)
    pg.wait_for_timeout(400)
    save_phone(pg.screenshot(), "app-transcript", scheme)
    pg.goto(BASE + project + "/search?q=pause")
    pg.locator("main input[name=q]").first.blur()
    pg.evaluate(top)
    pg.wait_for_timeout(300)
    save_phone(pg.screenshot(), "app-search", scheme)
    pg.set_viewport_size({"width": 390, "height": 900})
    pg.goto(BASE + project + "/ai")
    answer = pg.locator("article.answer").filter(has_text="Would people have stayed").first
    pg.evaluate("el => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 120)", answer.element_handle())
    pg.wait_for_timeout(300)
    box = answer.bounding_box()
    height = min(box["height"] + 28, 900 - box["y"] + 12)
    save_phone(pg.screenshot(clip={"x": 0, "y": box["y"] - 12, "width": 390, "height": height}), "app-answer", scheme)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        for scheme in ("light", "dark"):
            # a fresh browser for each scheme (a single-process Chromium ends with its first context)
            browser = p.chromium.launch(executable_path=CHROMIUM, args=ARGS) if CHROMIUM else p.chromium.launch()
            shoot(browser, scheme)
            browser.close()

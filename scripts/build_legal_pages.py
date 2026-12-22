"""Build the published legal pages in site/ from the texts in docs/legal/.

The Markdown files in docs/legal/ are the source. Run this after changing one of them and commit
the pages it writes:

    pip install markdown
    python3 scripts/build_legal_pages.py

English pages are the main ones; the Korean translations are linked from them, less prominently.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
LEGAL = ROOT / "docs" / "legal"
SITE = ROOT / "site"

# (source, output, title, lang, description, note under the text)
PAGES = [
    ("terms-of-service.md", "terms.html", "Terms of Service", "en",
     "The terms for the hosted Vaundro service.",
     '<p class="legal-alt">Korean translation: <a href="/ko/terms" lang="ko">서비스 이용약관</a></p>'),
    ("privacy-policy.en.md", "privacy-policy.html", "Privacy Policy", "en",
     "How the hosted Vaundro service handles personal information.",
     '<p class="legal-alt">Korean translation: <a href="/ko/privacy-policy" lang="ko">개인정보 처리방침</a></p>'),
    ("data-processing-agreement.md", "dpa.html", "Data Processing Agreement", "en",
     "The standard data processing agreement for hosted Vaundro customers.", ""),
    ("terms-of-service.ko.md", "ko/terms.html", "서비스 이용약관", "ko",
     "호스팅 Vaundro 서비스 이용약관(한국어 번역본).",
     '<p class="legal-alt">English: <a href="/terms" lang="en">Terms of Service</a></p>'),
    ("privacy-policy.ko.md", "ko/privacy-policy.html", "개인정보 처리방침", "ko",
     "호스팅 Vaundro 개인정보 처리방침(한국어 번역본).",
     '<p class="legal-alt">English: <a href="/privacy-policy" lang="en">Privacy Policy</a></p>'),
]

# Links in the texts point at the published addresses; on the site they become root-relative links.
_SITE_LINKS = {
    "https://vaundro.com/terms": "/terms",
    "https://vaundro.com/privacy-policy": "/privacy-policy",
    "https://vaundro.com/dpa": "/dpa",
    "https://vaundro.com/ko/terms": "/ko/terms",
    "https://vaundro.com/ko/privacy-policy": "/ko/privacy-policy",
}


def _style_href() -> str:
    """The stylesheet link exactly as the other pages write it, so its ?v= hash stays in step."""
    m = re.search(r'href="(style\.css\?v=[0-9a-f]+)"', (SITE / "privacy.html").read_text())
    if not m:
        raise SystemExit("could not find the stylesheet link in site/privacy.html")
    return m.group(1)


def _head_tail() -> tuple[str, str]:
    page = (SITE / "privacy.html").read_text()
    head = page[page.index("  <link rel=\"icon\""):page.index("</head>")]
    header = page[page.index("<body"):page.index("<main")]  # keeps the <body> tag and its classes
    return head, header


def build() -> list[Path]:
    head, header = _head_tail()
    written = []
    for src, out, title, lang, desc, note in PAGES:
        text = (LEGAL / src).read_text()
        body_md = text.split("\n", 1)[1]  # the page title comes from PAGES, not the file's heading
        body = markdown.markdown(body_md, extensions=["tables"])
        depth = out.count("/")
        prefix = "../" * depth
        for url, rel in _SITE_LINKS.items():
            body = body.replace(f'href="{url}"', f'href="{rel}"')
        page_head = head.replace('href="style.css', f'href="{prefix}style.css')
        page_header = header
        doc = f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} · Vaundro</title>
  <meta name="description" content="{html.escape(desc)}">
{page_head}</head>
{page_header}<main class="wrap legal">
    <h1>{html.escape(title)}</h1>
{body}
{note}
  </main>

  <footer class="wrap">
    <p><a href="/">Back to Vaundro</a></p>
  </footer>
</body>
</html>
"""
        path = SITE / out
        if path.exists():
            # Only the text changes; keep the published page's own head, header and footer.
            start, end = '<main class="wrap legal">', "  </main>"
            main = doc[doc.index(start):doc.index(end)]
            page = path.read_text()
            doc = page[:page.index(start)] + main + page[page.index(end):]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc)
        written.append(path)
    return written


if __name__ == "__main__":
    for p in build():
        print(p.relative_to(ROOT))

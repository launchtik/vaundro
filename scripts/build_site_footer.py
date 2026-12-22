"""Copy the site footer from site/index.html to every other page in site/.

The block between the footer:start and footer:end comments in index.html is the one source.
Edit it there, then run this and commit the pages it changes:

    python3 scripts/build_site_footer.py

A page's own notes (sources, trademark lines) sit outside the block and are kept.
"""
from __future__ import annotations

import re
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
BLOCK = re.compile(r"[ \t]*<!-- footer:start.*?<!-- footer:end -->", re.S)


def build() -> list[Path]:
    source = BLOCK.search((SITE / "index.html").read_text()).group(0)
    changed = []
    for page in sorted(SITE.glob("*.html")):
        text = page.read_text()
        new = BLOCK.sub(lambda _: source, text, count=1)
        if new != text:
            page.write_text(new)
            changed.append(page)
    return changed


if __name__ == "__main__":
    for p in build():
        print("updated", p.relative_to(SITE.parent))

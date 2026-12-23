"""Build the documentation pages at vaundro.com/docs from the guides in docs/.

The Markdown files in docs/ are the source, grouped as docs/README.md lists them. Run this after
changing a guide (or a page that the docs copy their header and footer from) and commit what it writes:

    pip install markdown
    python3 scripts/build_docs_pages.py

It writes site/docs/*.html, the docs block in site/sitemap.xml and the Documentation section of
site/llms.txt. tests/test_docs_site.py fails when the committed pages are out of date.
"""
from __future__ import annotations

import hashlib
import html
import re
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SITE = ROOT / "site"
OUT = SITE / "docs"
# docs.css has its own ?v=, so a browser never pairs an old copy (dark text) with the light pages.
DOCS_CSS_V = hashlib.sha256((OUT / "docs.css").read_bytes()).hexdigest()[:8]
BASE = "https://vaundro.com"
REPO = "https://github.com/launchtik/vaundro"

# Kept off the site: notes for whoever runs vaundro.com and the hosted service, and an internal
# test record. They stay on GitHub, and links to them point there.
INTERNAL = {
    "analytics.md", "dovetail-import-validation.md", "feature-inventory.md", "hosted.md",
    "railway-template.md", "release-checklist.md", "releases.md", "website.md",
}
SKIP_SECTIONS = {"For maintainers", "Keeping these pages right"}

# Search-result descriptions for guides whose opening paragraph doesn't work as one.
DESCRIPTIONS = {
    "accessibility.md": "How Vaundro was reviewed against WCAG 2.2 AA with automated checks and keyboard testing, what each check found, and what is still open.",
    "ai-providers.md": "Run Vaundro's AI on your own key: Anthropic, OpenAI, Azure OpenAI, Bedrock and other providers through LiteLLM, with no AI credits.",
    "alerts.md": "Get an email when your Vaundro server stops answering, errors pile up, a backup fails, recordings wait, email fails or a day costs far more than usual.",
    "email.md": "Set up email for a self-hosted Vaundro server: password reset links, the sign-up address check, notifications and billing notices.",
    "faq.md": "Short answers to common questions about Vaundro, the open-source research repository, each with a link to the guide that says more.",
    "hosted-guide.md": "Using Vaundro on app.vaundro.com: the free trial, plans and limits, paying and cancelling, members, two-factor sign-in, AI keys, recordings and export.",
    "semantic-search.md": "Small embedding models that run on your own server, measured against word search on interview answers: recall, ranking, speed and memory.",
    "tag-rules.md": "Tag new highlights by their words, with no AI: how tagging rules match phrases, who can change them, and how they read new interviews.",
}

LINK = re.compile(r"^- \[([^\]]+)\]\(([\w-]+\.md)\)(?::\s*(.*))?$")


def published() -> list[str]:
    return sorted(p.name for p in DOCS.glob("*.md") if p.name not in INTERNAL | {"README.md"})


def groups() -> list[tuple[str, list[tuple[str, str]]]]:
    """[(section, [(file, blurb)])] in docs/README.md's order, then any guide it doesn't list."""
    out: list[tuple[str, list[tuple[str, str]]]] = [("Start here", [("hosted-guide.md", ""), ("faq.md", "")])]
    section, listed = None, {"hosted-guide.md", "faq.md"}
    lines = (DOCS / "README.md").read_text().splitlines()
    for i, line in enumerate(lines):
        if line.startswith("## "):
            section = line[3:].strip()
            if section not in SKIP_SECTIONS:
                out.append((section, []))
        elif section and section not in SKIP_SECTIONS and (m := LINK.match(line)):
            blurb = m.group(3) or ""
            j = i + 1
            while j < len(lines) and lines[j].startswith("  "):  # wrapped list item
                blurb += " " + lines[j].strip()
                j += 1
            if m.group(2) in published():
                out[-1][1].append((m.group(2), blurb))
                listed.add(m.group(2))
    rest = [(f, "") for f in published() if f not in listed]
    if rest:
        out.append(("More guides", rest))
    return [(s, items) for s, items in out if items]


def slug(value: str, separator: str = "-") -> str:
    """GitHub's heading anchors, so links like installation.md#updating keep working."""
    value = re.sub(r"[^\w\- ]", "", value.strip().lower())
    return value.replace(" ", separator)


def _plain(md: str) -> str:
    md = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)
    return re.sub(r"[*_`]", "", " ".join(md.split()))


def _summary(text: str) -> str:
    """First paragraph after the title, as plain text, cut to a meta description's length."""
    s = ""
    for p in re.split(r"\n\s*\n", re.sub(r"<!--.*?-->", "", text.split("\n", 1)[1], flags=re.S)):
        p = p.strip()
        if not p or p.startswith(("#", "|", "```", "<", "!", "    ")):
            continue
        if p.startswith(("- ", "* ", "1. ")):
            p = "; ".join(re.sub(r"^(?:[-*]|\d+\.) ", "", line.strip()) for line in p.splitlines()) + "."
        s = (s + " " + _plain(p)).strip()
        if len(s) >= 110 and not s.endswith(":"):
            break
    s = re.sub(r"\b([\w-]+)\.md\b", r"\1", re.sub(r"^Status: ", "", s))
    if len(s) > 158:
        s = s[:155].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return s


def _prepare(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)  # release blocks: keep only their current text
    # Python-Markdown nests a list item's content at 4 spaces, and its fenced_code only works at the
    # left margin; GitHub (and these guides) nest at 2 or 3 and fence code inside list items.
    out, fence = [], None  # fence: the indent of an open fence inside a list item, or -1 at the margin
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        if line.lstrip().startswith("```"):
            if fence is None:
                fence = indent if indent else -1
                if fence > 0:
                    out.append("")
                    continue
            else:
                was, fence = fence, None
                if was > 0:
                    out.append("")
                    continue
        elif fence is not None and fence > 0:
            line = "        " + line[min(fence, indent):]  # an indented code block inside the item
        elif fence is None and 2 <= indent <= 3:
            line = "    " + line[indent:]
        out.append(line)
    return "\n".join(out) + "\n"


def _link(m: re.Match) -> str:
    target = m.group(1)
    if target.startswith(BASE + "/"):
        return f'href="{target[len(BASE):]}"'
    if re.match(r"^[a-z]+:|^#|^/", target):
        return m.group(0)
    path, _, anchor = target.partition("#")
    anchor = "#" + anchor if anchor else ""
    if "/" not in path and path in published():
        return f'href="/docs/{path[:-3]}{anchor}"'
    resolved = (DOCS / path).resolve().relative_to(ROOT).as_posix()
    kind = "tree" if path.endswith("/") or (ROOT / resolved).is_dir() else "blob"
    return f'href="{REPO}/{kind}/main/{resolved}{anchor}"'


def _chrome() -> tuple[str, str, str]:
    """Head links, header and footer of site/security.html, so the docs look like the rest of the site."""
    page = re.sub(r"\n?[ ]*<!--.*?-->", "", (SITE / "security.html").read_text(), flags=re.S)
    head = page[page.index('  <link rel="icon"'):page.index("</head>")]
    head = re.sub(r"  <meta property=\"og:(?:title|description|url)\".*\n", "", head)
    head = re.sub(r'href="((?:style|pages)\.css)', r'href="/\1', head)
    head = head.replace("</head>", "")
    header = page[page.index("  <header"):page.index("<main")]
    header = header.replace(' aria-current="page"', "").replace(
        '<a href="/security">Security</a>', '<a href="/security">Security</a>\n        <a href="/docs/" aria-current="page">Docs</a>')
    footer = page[page.index("  <footer"):page.index("</body>")]
    footer = re.sub(r'<a href="[^"]*docs#readme">Documentation</a>', '<a href="/docs/">Documentation</a>', footer)
    return head, header, footer


def _page(path: str, title: str, desc: str, body: str, head: str, header: str, footer: str) -> str:
    url = f"{BASE}{path}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <meta name="description" content="{html.escape(desc)}">
  <link rel="canonical" href="{url}">
  <meta property="og:title" content="{html.escape(title)}">
  <meta property="og:description" content="{html.escape(desc)}">
  <meta property="og:url" content="{url}">
{head}  <link rel="stylesheet" href="/docs/docs.css?v={DOCS_CSS_V}">
</head>
<body class="subpage">
{header}<main class="wrap docs">
{body}
  </main>

{footer}</body>
</html>
"""


def _nav(current: str | None, gs) -> str:
    rows = []
    for section, items in gs:
        links = "\n".join(
            f'        <li><a href="/docs/{f[:-3]}"{" aria-current=\"page\"" if f == current else ""}>'
            f"{html.escape(_title(f))}</a></li>" for f, _ in items)
        rows.append(f"      <p>{html.escape(section)}</p>\n      <ul>\n{links}\n      </ul>")
    return '    <nav class="docs-nav" aria-label="Guides">\n' + "\n".join(rows) + "\n    </nav>"


def _title(name: str) -> str:
    return (DOCS / name).read_text().split("\n", 1)[0].lstrip("# ").strip()


def build() -> list[Path]:
    head, header, footer = _chrome()
    gs = groups()
    OUT.mkdir(parents=True, exist_ok=True)
    written = []
    for name in published():
        text = (DOCS / name).read_text()
        title = _title(name)
        md = markdown.Markdown(extensions=["tables", "fenced_code", "toc"],
                               extension_configs={"toc": {"slugify": slug}})
        body = md.convert(_prepare(text.split("\n", 1)[1]))
        body = re.sub(r'href="([^"]+)"', _link, body)
        article = (f'    <article class="prose">\n      <p class="crumb"><a href="/docs/">Docs</a></p>\n'
                   f"      <h1>{html.escape(title)}</h1>\n{body}\n"
                   "    </article>")
        written.append(_write(OUT / f"{name[:-3]}.html", _page(
            f"/docs/{name[:-3]}", f"{title} · Vaundro docs", DESCRIPTIONS.get(name) or _summary(text),
            _nav(name, gs) + "\n" + article, head, header, footer)))

    cards = []
    for section, items in gs:
        lis = "\n".join(
            f'          <li><a href="/docs/{f[:-3]}">{html.escape(_title(f))}</a>'
            f"<span>{html.escape(_plain(b) or _summary((DOCS / f).read_text()))}</span></li>" for f, b in items)
        cards.append(f'      <section>\n        <h2>{html.escape(section)}</h2>\n        <ul class="docs-list">\n{lis}\n        </ul>\n      </section>')
    index = ('    <div class="ref-head">\n      <h1>Vaundro documentation.</h1>\n'
             '      <p class="lead">How to use Vaundro, run it on your own server, connect AI and transcription, '
             "and move your research in and out. The same guides live in the repository, next to the code they describe.</p>\n"
             "    </div>\n    <div class=\"docs-index\">\n" + "\n".join(cards) + "\n    </div>")
    written.append(_write(OUT / "index.html", _page(
        "/docs/", "Vaundro documentation: self-hosting, AI, transcription and the API",
        "Guides for Vaundro, the open-source research repository: self-hosting, the hosted service, AI, "
        "transcription, Dovetail import, MCP and the API.",
        index, head, header, footer)))

    # The served copies live under /en/ (scripts/build_i18n.py); the old /docs/ addresses redirect there.
    urls = ["/docs/"] + [f"/docs/{n[:-3]}" for n in published()]
    _splice(SITE / "sitemap.xml", "  <!-- docs:start -->\n", "  <!-- docs:end -->\n",
            "".join(f"  <url>\n    <loc>{BASE}/en{u}</loc>\n  </url>\n" for u in urls), before="</urlset>")
    llms = [f"- [Documentation index]({BASE}/en/docs/): every guide below"]
    for section, items in gs:
        llms.append(f"- {section}: " + ", ".join(f"[{_title(f)}]({BASE}/en/docs/{f[:-3]})" for f, _ in items))
    _splice(SITE / "llms.txt", "## Documentation\n\n", "\n## ", "\n".join(llms) + "\n")
    return written


def _write(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


def _splice(path: Path, start: str, end: str, middle: str, before: str | None = None) -> None:
    """Replace the text between two markers; add the markers before `before` the first time."""
    text = path.read_text()
    if start not in text:
        if before is None:
            raise SystemExit(f"{path.name}: no {start!r}")
        text = text.replace(before, start + end + before)
    a = text.index(start) + len(start)
    b = text.index(end, a)
    path.write_text(text[:a] + middle + text[b:])


if __name__ == "__main__":
    for p in build():
        print(p.relative_to(ROOT))

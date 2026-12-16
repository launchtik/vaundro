"""The documentation keeps up with the code: every setting is documented, and links between
documentation files point at files and headings that exist."""
import re
from pathlib import Path

from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
LINK = re.compile(r"\]\(([^)\s]+)\)")


def test_every_setting_is_in_configuration_md():
    text = (DOCS / "configuration.md").read_text()
    missing = [name.upper() for name in Settings.model_fields if f"`{name.upper()}`" not in text]
    assert not missing, f"add these settings to docs/configuration.md: {missing}"


def _anchors(path: Path) -> set[str]:
    """GitHub's heading anchors: lower case, punctuation dropped, spaces to hyphens."""
    found = set()
    in_code = False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            in_code = not in_code
        if in_code or not line.startswith("#"):
            continue
        heading = line.lstrip("#").strip().lower()
        heading = re.sub(r"[^\w\- ]", "", heading)
        found.add(heading.replace(" ", "-"))
    return found


def test_links_between_docs_resolve():
    sources = [ROOT / "README.md", ROOT / "SECURITY.md", ROOT / "CONTRIBUTING.md", ROOT / "CHANGELOG.md",
               *DOCS.glob("*.md")]
    broken = []
    for src in sources:
        for target in LINK.findall(src.read_text()):
            if re.match(r"[a-z]+:", target):  # https:, mailto:
                continue
            file_part, _, anchor = target.partition("#")
            dest = (src.parent / file_part).resolve() if file_part else src
            if not dest.exists():
                broken.append(f"{src.relative_to(ROOT)} -> {target}")
            elif anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
                broken.append(f"{src.relative_to(ROOT)} -> {target} (no such heading)")
    assert not broken, "broken links:\n" + "\n".join(broken)


# ---------- The website (site/) ----------
SITE = ROOT / "site"


def test_site_pages_load_the_current_styles_and_scripts():
    """Each page's ?v= is the hash from docs/website.md, so browsers fetch changed files."""
    import hashlib
    names = ["style.css", "pages.css", "objects.js", "smooth-scroll.js", "home.js", "connectors.js"]
    v = hashlib.sha256(b"".join((SITE / n).read_bytes() for n in names)).hexdigest()[:8]
    stale = [p.name for p in SITE.glob("*.html")
             if set(re.findall(r"\?v=([0-9a-f]+)", p.read_text())) - {v}]
    assert not stale, f"update ?v= to {v} (recipe in docs/website.md) in: {stale}"


def test_site_landmarks_have_their_own_names():
    """Two landmarks or regions named by the same heading read the same to a screen reader."""
    dupes = []
    for page in SITE.glob("*.html"):
        html = re.sub(r"<!--.*?-->", "", page.read_text(), flags=re.S)
        ids = re.findall(r'aria-labelledby="([^"]+)"', html)
        dupes += [f"{page.name}: {i}" for i in sorted(set(ids)) if ids.count(i) > 1]
    assert not dupes, f"each aria-labelledby id should name one element: {dupes}"


def test_waitlist_text_answers_have_a_length_limit():
    html = (SITE / "index.html").read_text()
    inputs = re.findall(r"<input\b[^>]*>", html)
    free_text = [i for i in inputs if 'type="text"' in i]
    assert free_text and all("maxlength=" in i for i in free_text), free_text


def test_every_font_file_is_used():
    css = (SITE / "style.css").read_text()
    unused = [f.name for f in (SITE / "fonts").glob("*.woff2") if f"fonts/{f.name}" not in css]
    assert not unused, f"no @font-face uses: {unused}"

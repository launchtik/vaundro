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
    names = ["style.css", "pages.css", "smooth-scroll.js", "home.js", "pages.js"]
    v = hashlib.sha256(b"".join((SITE / n).read_bytes() for n in names)).hexdigest()[:8]
    stale = [p.name for p in SITE.glob("*.html")
             if set(re.findall(r"(?<!tools\.css)\?v=([0-9a-f]+)", p.read_text())) - {v}]
    assert not stale, f"update ?v= to {v} (recipe in docs/website.md) in: {stale}"


def test_site_docs_and_tools_css_carry_their_own_version():
    """docs.css and tools.css keep their own ?v=, so an old dark copy is never paired with a light page."""
    import hashlib
    for css in ["docs/docs.css", "tools.css"]:
        v = hashlib.sha256((SITE / css).read_bytes()).hexdigest()[:8]
        stale = [str(p.relative_to(SITE)) for p in SITE.rglob("*.html")
                 if f'/{css}"' in p.read_text() or set(re.findall(rf"/{css}\?v=([0-9a-f]+)", p.read_text())) - {v}]
        assert not stale, f"{css}: rebuild or update ?v= to {v} in: {stale[:5]}"


def test_site_landmarks_have_their_own_names():
    """Two landmarks or regions named by the same heading read the same to a screen reader."""
    dupes = []
    for page in SITE.glob("*.html"):
        html = re.sub(r"<!--.*?-->", "", page.read_text(), flags=re.S)
        ids = re.findall(r'aria-labelledby="([^"]+)"', html)
        dupes += [f"{page.name}: {i}" for i in sorted(set(ids)) if ids.count(i) > 1]
    assert not dupes, f"each aria-labelledby id should name one element: {dupes}"


def test_site_pages_share_one_footer():
    """Every page carries the footer block from index.html (scripts/build_site_footer.py copies it)."""
    block = re.compile(r"[ \t]*<!-- footer:start.*?<!-- footer:end -->", re.S)
    source = block.search((SITE / "index.html").read_text()).group(0)
    off = [p.name for p in SITE.glob("*.html") if p.name != "404.html"
           and [m.group(0) for m in block.finditer(p.read_text())] != [source]]
    assert not off, f"run python scripts/build_site_footer.py and commit: {off}"
    # Every footer link to a page on this site points at a page that exists.
    missing = [h for h in re.findall(r'href="/([a-z0-9-]+)[#"]', source) if not (SITE / f"{h}.html").exists()]
    assert not missing, f"footer links to pages that don't exist: {missing}"


def test_every_font_file_is_used():
    css = (SITE / "style.css").read_text()
    unused = [f.name for f in (SITE / "fonts").glob("*.woff2") if f"fonts/{f.name}" not in css]
    assert not unused, f"no @font-face uses: {unused}"


def test_legal_pages_rebuild_without_changes(tmp_path, monkeypatch):
    """scripts/build_legal_pages.py reproduces the published legal pages from docs/legal/."""
    import importlib.util
    import shutil

    import pytest

    pytest.importorskip("markdown")
    spec = importlib.util.spec_from_file_location("build_legal_pages", ROOT / "scripts" / "build_legal_pages.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    shutil.copytree(ROOT / "site", tmp_path / "site")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    changed = [str(p.relative_to(tmp_path / "site")) for p in build.build()
               if p.read_text() != (ROOT / "site" / p.relative_to(tmp_path / "site")).read_text()]
    assert not changed, f"run python scripts/build_legal_pages.py and commit: {changed}"

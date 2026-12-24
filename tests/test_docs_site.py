"""The docs pages at vaundro.com/docs (site/docs/), built by scripts/build_docs_pages.py."""
import html
import importlib.util
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"


def _build_module():
    pytest.importorskip("markdown")
    spec = importlib.util.spec_from_file_location("build_docs_pages", ROOT / "scripts" / "build_docs_pages.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_docs_pages_rebuild_without_changes(tmp_path, monkeypatch):
    build = _build_module()
    shutil.copytree(SITE, tmp_path / "site")
    monkeypatch.setattr(build, "SITE", tmp_path / "site")
    monkeypatch.setattr(build, "OUT", tmp_path / "site" / "docs")
    written = build.build() + [tmp_path / "site" / "sitemap.xml", tmp_path / "site" / "llms.txt"]
    # build_i18n.py runs last and adds the Korean links to sitemap.xml and llms.txt
    spec = importlib.util.spec_from_file_location("build_i18n", ROOT / "scripts" / "build_i18n.py")
    i18n = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(i18n)
    monkeypatch.setattr(i18n, "SITE", tmp_path / "site")
    monkeypatch.setattr(i18n, "I18N", tmp_path / "i18n")
    shutil.copytree(ROOT / "i18n", tmp_path / "i18n")
    i18n.build()
    changed = [str(p.relative_to(tmp_path / "site")) for p in written
               if p.read_text() != (SITE / p.relative_to(tmp_path / "site")).read_text()]
    stray = sorted({p.name for p in (SITE / "docs").glob("*.html")} - {p.name for p in written})
    assert not changed and not stray, f"run python scripts/build_docs_pages.py and commit: {changed or stray}"


def test_internal_docs_stay_off_the_site():
    build = _build_module()
    for name in build.INTERNAL:
        assert (ROOT / "docs" / name).exists(), f"{name} is listed as internal but no longer exists"
        assert not (SITE / "docs" / name.replace(".md", ".html")).exists()
    assert not list((SITE / "docs").glob("agent-briefs*"))


def test_docs_links_and_anchors_resolve():
    ids = {p.stem: set(re.findall(r'id="([^"]+)"', p.read_text())) for p in (SITE / "docs").glob("*.html")}
    broken = []
    for page in (SITE / "docs").glob("*.html"):
        for slug, anchor in re.findall(r'href="/docs/([\w-]*)(?:#([^"]*))?"', page.read_text()):
            target = slug or "index"
            if target not in ids or (anchor and anchor not in ids[target]):
                broken.append(f"{page.name} -> /docs/{slug}#{anchor}")
        for anchor in re.findall(r'href="#([^"]+)"', page.read_text()):
            if anchor not in ids[page.stem]:
                broken.append(f"{page.name} -> #{anchor}")
    assert not broken, broken


def test_every_docs_page_has_a_title_and_description():
    for page in (SITE / "docs").glob("*.html"):
        text = page.read_text()
        assert re.search(r"<title>[^<]{10,}</title>", text), page.name
        desc = re.search(r'<meta name="description" content="([^"]*)"', text).group(1)
        assert 50 <= len(html.unescape(desc)) <= 160, (page.name, desc)

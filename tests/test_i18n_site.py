"""The /en/ and /ko/ copies of the site, built by scripts/build_i18n.py."""
import importlib.util
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"


def _build(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build_i18n", ROOT / "scripts" / "build_i18n.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    shutil.copytree(SITE, tmp_path / "site")
    shutil.copytree(ROOT / "i18n", tmp_path / "i18n")
    monkeypatch.setattr(mod, "SITE", tmp_path / "site")
    monkeypatch.setattr(mod, "I18N", tmp_path / "i18n")
    return mod


def test_site_copies_rebuild_without_changes(tmp_path, monkeypatch):
    build = _build(tmp_path, monkeypatch)
    written = build.build()
    changed = [str(p.relative_to(tmp_path)) for p in written
               if p.read_text() != (ROOT / p.relative_to(tmp_path)).read_text()]
    made = {p.relative_to(tmp_path / "site") for lang in ("en", "ko") for p in (tmp_path / "site" / lang).glob("**/*.html")}
    stray = sorted(str(p) for lang in ("en", "ko") for p in (SITE / lang).glob("**/*.html")
                   if p.relative_to(SITE) not in made)
    assert not changed and not stray, f"run python3 scripts/build_i18n.py and commit: {changed or stray}"


def test_pieces_never_overlap():
    spec = importlib.util.spec_from_file_location("build_i18n", ROOT / "scripts" / "build_i18n.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    for path, src in build.sources().items():
        pieces = build.pieces(src.read_text())
        assert all(a[1] <= b[0] for a, b in zip(pieces, pieces[1:])), path


def test_a_translated_page_gets_its_korean_copy_and_button(tmp_path, monkeypatch):
    build = _build(tmp_path, monkeypatch)
    english = json.loads((tmp_path / "i18n" / "en.json").read_text())
    # Stand-in "translation": the English marked, so the test can see it was swapped in.
    (tmp_path / "i18n" / "ko.json").write_text(json.dumps({k: v + " [t]" for k, v in english.items()}))
    build.build()
    ko = (tmp_path / "site" / "ko" / "about.html").read_text()
    assert '<html lang="ko"' in ko and "[t]" in ko
    assert 'hreflang="en" href="https://vaundro.com/en/about"' in ko
    assert 'href="/en/about" hreflang="en"' in ko and 'href="/ko/security"' in ko
    assert 'href="/ko/terms"' not in ko or (tmp_path / "site" / "ko" / "terms.html").exists()
    en = (tmp_path / "site" / "en" / "about.html").read_text()
    assert 'href="/ko/about" hreflang="ko"' in en and "[t]" not in en
    assert (tmp_path / "site" / "ko" / "docs" / "faq.html").exists()
    assert "https://vaundro.com/ko/about" in (tmp_path / "site" / "sitemap.xml").read_text()


def test_untranslated_pages_have_no_korean_copy_or_button(tmp_path, monkeypatch):
    build = _build(tmp_path, monkeypatch)
    english = json.loads((tmp_path / "i18n" / "en.json").read_text())
    (tmp_path / "i18n" / "ko.json").write_text(json.dumps({k: v for k, v in list(english.items())[:10]}))
    build.build()
    assert not (tmp_path / "site" / "ko" / "about.html").exists()
    assert "lang-switch" not in (tmp_path / "site" / "en" / "about.html").read_text()


def test_import_refuses_broken_markup(tmp_path, monkeypatch):
    build = _build(tmp_path, monkeypatch)
    english = json.loads((tmp_path / "i18n" / "en.json").read_text())
    k = next(k for k, v in english.items() if "<a href=" in v)
    ko = tmp_path / "i18n" / "ko.json"
    before = ko.read_text() if ko.exists() else None
    bad = tmp_path / "chunk.json"
    bad.write_text(json.dumps({k: "no link left"}))
    n, errors = build.import_files([bad])
    assert errors and (ko.read_text() if ko.exists() else None) == before
    good = tmp_path / "chunk2.json"
    good.write_text(json.dumps({k: english[k]}))
    assert build.import_files([good]) == (1, [])


def test_old_addresses_redirect_and_files_stay_reachable():
    rules = (SITE / "_redirects").read_text().splitlines()
    sources = [r.split()[0] for r in rules if r and not r.startswith("#")]
    assert "/about" in sources and "/docs/faq" in sources and "/" in sources
    assert not any("*" in s for s in sources)  # a wildcard would also catch /docs/docs.css


def test_root_is_the_english_home_and_opens_korean_for_korean_visitors():
    """vaundro.com/ serves the English home (canonical, so Google lists the bare domain); a saved KO choice,
    or a browser that lists Korean before English, moves the visitor to /ko/."""
    import re
    import subprocess
    import pytest

    assert "/ /en/ 200" in (SITE / "_redirects").read_text().splitlines()
    page = (SITE / "en" / "index.html").read_text()
    assert '<link rel="canonical" href="https://vaundro.com/">' in page
    assert '<link rel="alternate" hreflang="x-default" href="https://vaundro.com/">' in page
    assert 'href="/" hreflang="en"' in (SITE / "ko" / "index.html").read_text()  # KO page's EN button
    assert "<loc>https://vaundro.com/</loc>" in (SITE / "sitemap.xml").read_text()
    assert not (SITE / "lang").exists()
    if not shutil.which("node"):
        pytest.skip("node not installed")
    script = next(s for s in re.findall(r"<script>(.*?)</script>", page, re.S) if "location.pathname" in s)

    def opens(languages, saved=None, path="/"):
        js = (f"let to = 'stays'; const localStorage = {{getItem: () => {json.dumps(saved)}}};"
              f"const navigator = {{languages: {json.dumps(languages)}}};"
              f"const location = {{pathname: {json.dumps(path)}, search: '', hash: '', replace: (u) => {{ to = u; }}}};"
              f"{script}; console.log(to);")
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout.strip()

    assert opens(["ko-KR", "en-US"]) == "/ko/"
    assert opens(["en-US", "ko"]) == "stays"
    assert opens(["de-DE"]) == "stays"
    assert opens(["de", "ko"]) == "/ko/"
    assert opens(["ko-KR"], saved="en") == "stays"
    assert opens(["en-US"], saved="ko") == "/ko/"
    assert opens(["ko-KR"], path="/en/") == "stays"  # only the bare domain picks a language


def test_search_engines_and_link_previews_see_both_languages():
    sitemap = (SITE / "sitemap.xml").read_text()
    assert '"</loc>' not in sitemap and '")' not in (SITE / "llms.txt").read_text()
    assert '<xhtml:link rel="alternate" hreflang="ko" href="https://vaundro.com/ko/about"/>' in sitemap
    assert "<loc>https://vaundro.com/ko/terms</loc>" in sitemap
    assert "https://vaundro.com/ko/about" in (SITE / "llms.txt").read_text()
    for page in ("about.html", "terms.html"):
        ko = (SITE / "ko" / page).read_text()
        assert 'og:locale" content="ko_KR"' in ko and "https://vaundro.com/og-ko.png" in ko
        assert f'rel="canonical" href="https://vaundro.com/ko/{page[:-5]}"' in ko
    assert '"inLanguage": "ko"' in (SITE / "ko" / "index.html").read_text()
    assert 'og:locale" content="en_US"' in (SITE / "en" / "about.html").read_text()
    assert (SITE / "og-ko.png").exists()

"""Build the English (/en/) and Korean (/ko/) copies of the site from the pages in site/.

The pages in site/*.html and site/docs/*.html stay the one source: edit them as before (and run
build_docs_pages.py, build_site_footer.py or release.py as usual), then run this last and commit
what it writes:

    python3 scripts/build_i18n.py                 # site/en/, site/ko/, _redirects, i18n/en.json
    python3 scripts/build_i18n.py export OUT_DIR  # the English text still without Korean, in chunks
    python3 scripts/build_i18n.py import FILE...  # check translated chunks, add them to i18n/ko.json

Every piece of page text (a paragraph, heading, list item, button, title, description, alt text,
`data-t-*` attribute) is one entry keyed by a hash of its English, so a translation stays with
the English it was made from. i18n/en.json lists them all; i18n/ko.json holds the Korean that
the maintainer translated (Claude doesn't write it). A Korean page is built only when every entry
on it has Korean, so /ko/ never shows a half-translated page; pages without one keep their English
only, with no language button. Mark anything that must stay as it is with translate="no".

The old addresses (/about, /docs/faq) redirect to /en/ through site/_redirects.
tests/test_i18n_site.py fails when the committed output is out of date.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
I18N = ROOT / "i18n"
BASE = "https://vaundro.com"
LANGS = ("en", "ko")
LOCALE = {"en": "en_US", "ko": "ko_KR"}

# Served at the root as they are: the 404 page, and the legal texts, which the lawyer approved in
# English and which already have their own Korean copies (/ko/terms, /ko/privacy-policy).
KEEP_ENGLISH = {"404", "terms", "privacy-policy", "dpa", "privacy"}
LEGAL_KO = {"terms": "terms", "privacy-policy": "privacy-policy"}  # English page -> its Korean copy

INLINE = {"a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "dfn", "em", "i", "kbd", "mark",
          "q", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
SKIP = {"script", "style", "svg", "pre", "math", "iframe", "video", "audio", "canvas"}
ATTRS = {"alt", "title", "aria-label", "placeholder"}
META = {"description", "twitter:title", "twitter:description", "twitter:image:alt",
        "og:title", "og:description", "og:image:alt"}
LD_KEYS = {"name", "description", "text", "headline", "caption"}
LETTER = re.compile(r"[A-Za-z]")


def key(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:10]


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class Node:
    def __init__(self, tag, attrs, start, open_end):
        self.tag, self.attrs, self.start, self.open_end = tag, dict(attrs), start, open_end
        self.close_start = self.end = open_end
        self.children: list[Node] = []


class Tree(HTMLParser):
    """Elements with their offsets in the source; comments count as children that split text."""

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.lines = [0]
        for m in re.finditer("\n", text):
            self.lines.append(m.end())
        self.root = Node("#root", [], 0, 0)
        self.stack = [self.root]
        self.feed(text)
        self.close()
        while len(self.stack) > 1:  # unclosed elements end with the document
            self.stack.pop().close_start = len(text)
        self.root.close_start = self.root.end = len(text)

    def _at(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self._at()
        node = Node(tag, attrs, start, start + len(self.get_starttag_text()))
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        start = self._at()
        self.stack[-1].children.append(Node(tag, attrs, start, start + len(self.get_starttag_text())))

    def handle_endtag(self, tag):
        start = self._at()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                for node in self.stack[i:]:
                    node.close_start = start
                    node.end = self.text.index(">", start) + 1
                del self.stack[i:]
                return

    def handle_comment(self, data):
        start = self._at()
        self.stack[-1].children.append(Node("#comment", [], start, start + len(data) + 7))


def _inline(node: Node) -> bool:
    return node.tag in INLINE and all(_inline(c) for c in node.children)


def _attr_span(text: str, node: Node, name: str):
    m = re.search(r'\s%s="([^"]*)"' % re.escape(name), text[node.start:node.open_end])
    return (node.start + m.start(1), node.start + m.end(1)) if m else None


def pieces(text: str):
    """[(start, end, english, kind)] for every translatable piece, in order, never overlapping; kind is text, attr or ld."""
    out = []

    def attrs(node):
        names = [n for n in node.attrs if n in ATTRS or n.startswith("data-t-")]
        if node.tag == "meta" and (node.attrs.get("name") in META or node.attrs.get("property") in META):
            names.append("content")
        for name in names:
            span = _attr_span(text, node, name)
            if span and LETTER.search(text[span[0]:span[1]]):
                out.append((span[0], span[1], text[span[0]:span[1]], "attr"))

    def walk(node):
        if node.attrs.get("translate") == "no":
            return
        if node.tag == "script" and node.attrs.get("type") == "application/ld+json":
            out.append((node.open_end, node.close_start, None, "ld"))  # JSON-LD: strings handled whole
            return
        if node.tag in SKIP:
            return
        attrs(node)
        pos, run = node.open_end, []

        def flush(upto):
            raw = text[pos:upto]
            lead = len(raw) - len(raw.lstrip())
            start, end = pos + lead, pos + lead + len(raw.strip())
            if len(run) == 1 and (run[0].start, run[0].end) == (start, end):
                walk(run[0])  # one element around the whole run: take its words, not its tag
            elif LETTER.search(re.sub(r"<code>.*?</code>|<[^>]*>", "", text[start:end], flags=re.S)):
                out.append((start, end, text[start:end], "text"))
            run.clear()

        for child in node.children:
            if child.tag != "#comment" and _inline(child) and child.attrs.get("translate") != "no":
                run.append(child)
                continue
            flush(child.start)
            if child.tag != "#comment":
                walk(child)
            pos = child.end
        flush(node.close_start)

    walk(Tree(text).root)
    return sorted(out)


def _ld_strings(obj, found):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in LD_KEYS and isinstance(v, str) and LETTER.search(v):
                found.append(v)
            else:
                _ld_strings(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _ld_strings(v, found)


def _ld_translate(obj, tr):
    if isinstance(obj, dict):
        return {k: tr[key(norm(v))] if k in LD_KEYS and isinstance(v, str) and LETTER.search(v)
                else _ld_translate(v, tr) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_ld_translate(v, tr) for v in obj]
    return obj


def entries(text: str) -> list[str]:
    """The English of every piece on a page, normalised, in page order."""
    found = []
    for start, end, english, _ in pieces(text):
        if english is None:
            _ld_strings(json.loads(text[start:end]), found)
        else:
            found.append(english)
    return [norm(e) for e in found]


def translate(text: str, tr: dict[str, str]) -> str:
    out, pos = [], 0
    for start, end, english, kind in pieces(text):
        out.append(text[pos:start])
        if english is None:
            data = _ld_translate(json.loads(text[start:end]), tr)
            indent = re.match(r"\s*", text[start:end]).group(0)
            out.append(indent + json.dumps(data, ensure_ascii=False) + "\n  ")
        else:
            done = tr[key(norm(english))]
            out.append(done.replace('"', "&quot;") if kind == "attr" else done)  # a quote would end the attribute
        pos = end
    out.append(text[pos:])
    return "".join(out)


# ---------- Pages and addresses ----------

def sources() -> dict[str, Path]:
    """URL path (no leading slash, "" for home, "docs/" for the docs index) -> source page."""
    pages = {}
    for p in sorted(SITE.glob("*.html"), key=lambda p: (p.stem != "index", p.stem)):  # home first
        if p.stem not in KEEP_ENGLISH:
            pages["" if p.stem == "index" else p.stem] = p
    for p in sorted((SITE / "docs").glob("*.html")):
        pages["docs/" if p.stem == "index" else f"docs/{p.stem}"] = p
    return pages


def url(lang: str, path: str) -> str:
    """The English home is vaundro.com/ itself, so Google lists the bare domain; /en/ serves the same file."""
    return "/" if (lang, path) == ("en", "") else f"/{lang}/{path}"


# On the English home at vaundro.com/: open /ko/ for a visitor who last picked KO with the language
# button, or whose browser lists Korean before English. Crawlers and everyone else stay on English.
PICK_KO = """  <script>
    (function () {
      if (location.pathname !== "/") return;
      var lang = "en";
      try { var saved = localStorage.getItem("vaundro-lang"); } catch (_) {}
      if (saved === "en" || saved === "ko") lang = saved;
      else {
        var prefs = navigator.languages || [navigator.language || ""];
        for (var i = 0; i < prefs.length; i++) {
          var p = String(prefs[i]).toLowerCase();
          if (p.indexOf("ko") === 0) { lang = "ko"; break; }
          if (p.indexOf("en") === 0) break;
        }
      }
      if (lang === "ko") location.replace("/ko/" + location.search + location.hash);
    })();
  </script>
"""


def out_file(lang: str, path: str) -> Path:
    if path in ("", "docs/"):
        return SITE / lang / path / "index.html"
    return SITE / lang / f"{path}.html"


LINK = re.compile(r'(href="|content="|"url": "|"item": "|\]\()(?:https://vaundro\.com)?(/[\w/-]*)(?=[#"?)])')


def relink(text: str, lang: str, has: dict[str, set[str]]) -> str:
    """Point links at pages we serve in `lang` (English when a page has no Korean copy yet)."""
    def sub(m):
        path = m.group(2).lstrip("/")
        path = "docs/" if path == "docs" else path
        if path not in has["en"]:
            return m.group(0)
        to = lang if path in has[lang] else "en"
        full = m.group(0).startswith(m.group(1) + "https://")
        return f"{m.group(1)}{BASE if full else ''}{url(to, path)}"
    return LINK.sub(sub, text)


ASSET = re.compile(r'((?:href|src|srcset|poster)=")(?!/|#|[a-z]+:|\{\{)([^"]+")')


def switch(lang: str, target: str | None) -> str:
    """EN | KO at the right of the header; `target` is the other language's copy (None while there is none)."""
    links = []
    for code in LANGS:
        if code == lang:
            links.append(f'<a class="keep" lang="{code}" aria-current="true" translate="no">{code.upper()}</a>')
        else:
            href = f' href="{target}" hreflang="{code}"' if target else ""
            links.append(f'<a class="keep"{href} lang="{code}" translate="no">{code.upper()}</a>')
    return f'\n        <div class="lang-switch" role="group" aria-label="Language">{"".join(links)}</div>'


def with_switch(text: str, lang: str, target: str | None) -> str:
    return re.sub(r'(<header class="top[^"]*">.*?<nav aria-label="Main">.*?)(\n\s*</nav>)',
                  lambda m: m.group(1) + switch(lang, target) + m.group(2), text, count=1, flags=re.S)


def target_of(lang: str, path: str, has) -> str | None:
    other = "ko" if lang == "en" else "en"
    return url(other, path) if path in has[other] else None


def ko_fonts() -> str:
    links = ""
    for css in ("i18n.css", "fonts/ko/fonts.css"):
        v = hashlib.sha256((SITE / css).read_bytes()).hexdigest()[:8]
        links += f'  <link rel="stylesheet" href="/{css}?v={v}">\n'
    return links


def legal_ko_fonts() -> list[Path]:
    """The Korean legal pages come from build_legal_pages.py; give them the Korean fonts too."""
    out = []
    for name in LEGAL_KO.values():
        f = SITE / "ko" / f"{name}.html"
        text = re.sub(r'  <link rel="stylesheet" href="/(?:i18n|fonts/ko/fonts)\.css\?v=[0-9a-f]+">\n', "", f.read_text())
        f.write_text(text.replace("</head>", ko_fonts() + "</head>", 1))
        out.append(f)
    return out


def page_html(lang: str, path: str, source: str, has, tr) -> str:
    target = target_of(lang, path, has)
    text = with_switch(source, lang, target) if target else source
    if lang == "ko":
        text = translate(text, tr).replace('<html lang="en"', '<html lang="ko"', 1)
        text = text.replace(f'content="{BASE}/og.png"', f'content="{BASE}/og-ko.png"')
        text = text.replace('"inLanguage": "en"', '"inLanguage": "ko"')
    text = ASSET.sub(lambda m: m.group(1) + "/" + m.group(2), text)
    text = relink(text, lang, has)
    if target:  # relink sent the button's "/" (the English home) to this page's own language
        text = re.sub(r'(<a class="keep") href="[^"]*" hreflang=', rf'\1 href="{target}" hreflang=', text, count=1)
    v = hashlib.sha256((SITE / "i18n.css").read_bytes()).hexdigest()[:8]
    # Korean fonts load only on Korean pages
    head = ko_fonts() if lang == "ko" else f'  <link rel="stylesheet" href="/i18n.css?v={v}">\n'
    if (lang, path) == ("en", ""):
        head += PICK_KO
    if target:  # remembers the EN / KO choice for vaundro.com/ (PICK_KO reads it)
        jv = hashlib.sha256((SITE / "i18n.js").read_bytes()).hexdigest()[:8]
        head += f'  <script src="/i18n.js?v={jv}" defer></script>\n'
    if 'property="og:type"' in text:  # link previews: Korean for /ko/, English for /en/
        head += f'  <meta property="og:locale" content="{LOCALE[lang]}">\n'
        if target:
            head += f'  <meta property="og:locale:alternate" content="{LOCALE["ko" if lang == "en" else "en"]}">\n'
    if target:
        for code in LANGS:
            head += f'  <link rel="alternate" hreflang="{code}" href="{BASE}{url(code, path)}">\n'
        head += f'  <link rel="alternate" hreflang="x-default" href="{BASE}{url("en", path)}">\n'
    return text.replace("</head>", head + "</head>", 1)


def load(lang: str) -> dict[str, str]:
    f = I18N / f"{lang}.json"
    return json.loads(f.read_text()) if f.exists() else {}


def build() -> list[Path]:
    pages = {path: src.read_text() for path, src in sources().items()}
    # The language button's own words count as page text, so a page needs them translated too.
    found = {path: entries(with_switch(text, "en", None)) for path, text in pages.items()}
    english = {key(e): e for path in pages for e in found[path]}
    ko = load("ko")
    has = {"en": set(pages), "ko": {p for p in pages if all(key(e) in ko for e in found[p])}}

    for lang in LANGS:
        for sub in (SITE / lang).glob("**/*.html"):
            if not (lang == "ko" and sub.stem in LEGAL_KO.values() and sub.parent == SITE / "ko"):
                sub.unlink()
    written = []
    for lang in LANGS:
        for path in sorted(has[lang]):
            out = out_file(lang, path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(page_html(lang, path, pages[path], has, ko))
            written.append(out)

    written += legal_ko_fonts()
    I18N.mkdir(exist_ok=True)
    (I18N / "en.json").write_text(json.dumps(english, ensure_ascii=False, indent=1) + "\n")
    written.append(I18N / "en.json")

    # One rule a page, no /docs/* wildcard: redirects win over files, and /docs/docs.css must stay.
    rules = ["# Written by scripts/build_i18n.py: the old addresses moved under /en/; / serves the English home (/en/).", "/ /en/ 200", "/docs /en/docs/ 301"]
    rules += [f"/{p} /en/{p} 301" for p in sorted(pages) if p]
    (SITE / "_redirects").write_text("\n".join(rules) + "\n")
    written.append(SITE / "_redirects")

    for name in ("sitemap.xml", "llms.txt"):
        f = SITE / name
        text = re.sub(r"[ \t]*<!-- ko:start -->.*?<!-- ko:end -->\n", "", f.read_text(), flags=re.S)
        text = re.sub(r"## Korean \(한국어\)\n.*?(?=## |\Z)", "", text, flags=re.S)  # llms.txt section
        text = re.sub(r'(https://vaundro\.com/[\w/-]*)"(?=[<)])', r"\1", text)  # stray quotes an earlier build left
        text = re.sub(r"https://vaundro\.com/en/(?=[<)#\s])", "https://vaundro.com/", text)  # the English home is /
        text = re.sub(r"https://vaundro\.com(/[\w/-]*)(?=[<)#\s])", lambda m: relink(f'href="{m.group(0)}"', "en", has)[6:-1], text)
        if name == "sitemap.xml":
            text = sitemap(text, has)
        elif has["ko"]:  # before "## Optional", which AI tools may skip
            head, sep, tail = text.partition("## Optional")
            text = head.rstrip("\n") + "\n\n" + llms_ko(has) + "\n\n" + sep + tail
        f.write_text(text)
        written.append(f)
    return written


def pairs(has) -> dict[str, str]:
    """English address -> its Korean copy, for every page that has one."""
    out = {f"{BASE}{url('en', p)}": f"{BASE}/ko/{p}" for p in has["ko"]}
    out.update({f"{BASE}/{en}": f"{BASE}/ko/{ko}" for en, ko in LEGAL_KO.items()})
    return out


def sitemap(text: str, has) -> str:
    """Korean copies with their English page's date, and hreflang links both ways (Google, Bing, Naver)."""
    text = re.sub(r'\n\s*<xhtml:link [^>]*/>', "", text)
    text = re.sub(r'<urlset[^>]*>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                  'xmlns:xhtml="http://www.w3.org/1999/xhtml">', text, count=1)
    ko_of = pairs(has)

    def alternates(en: str, ko: str) -> str:
        return "".join(f'\n    <xhtml:link rel="alternate" hreflang="{c}" href="{u}"/>'
                       for c, u in (("en", en), ("ko", ko), ("x-default", en)))
    dates = {}

    def add(m):
        loc, rest = m.group(1), m.group(2)
        d = re.search(r"<lastmod>(.*?)</lastmod>", rest)
        if d:
            dates[loc] = d.group(1)
        return m.group(0) + (alternates(loc, ko_of[loc]) if loc in ko_of else "")
    text = re.sub(r"<loc>([^<]*)</loc>((?:\n\s*<lastmod>[^<]*</lastmod>)?)", add, text)
    block = ""
    for en, ko in sorted(ko_of.items(), key=lambda kv: kv[1]):
        date = f"\n    <lastmod>{dates[en]}</lastmod>" if en in dates else ""
        block += f"  <url>\n    <loc>{ko}</loc>{date}{alternates(en, ko)}\n  </url>\n"
    return text.replace("</urlset>", f"  <!-- ko:start -->\n{block}  <!-- ko:end -->\n</urlset>")


def llms_ko(has) -> str:
    """The Korean pages for AI assistants, each under its own Korean title (the maintainer's translation)."""
    lines = ["## Korean (한국어)", "",
             "Vaundro is written 바운드로 in Korean. Every page below is the Korean copy of the English page.", ""]
    for p in sorted(has["ko"]):
        title = re.search(r"<title>(.*?)</title>", out_file("ko", p).read_text(), re.S).group(1)
        lines.append(f"- [{html.unescape(norm(title))}]({BASE}/ko/{p})")
    for ko in LEGAL_KO.values():
        title = re.search(r"<title>(.*?)</title>", (SITE / "ko" / f"{ko}.html").read_text(), re.S).group(1)
        lines.append(f"- [{html.unescape(norm(title))}]({BASE}/ko/{ko})")
    return "\n".join(lines)


# ---------- Handing text to the translator and taking it back ----------

def export(out_dir: Path, max_chars: int = 10000) -> list[Path]:
    """The entries without Korean, in page order, split into chunks a chat can take in one go."""
    english, ko = load("en"), load("ko")
    todo = [k for k in english if k not in ko]
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks, cur, size = [], {}, 0
    for k in todo:
        if cur and size + len(english[k]) > max_chars:
            chunks.append(cur)
            cur, size = {}, 0
        cur[k] = english[k]
        size += len(english[k])
    if cur:
        chunks.append(cur)
    files = []
    for i, chunk in enumerate(chunks, 1):
        f = out_dir / f"chunk-{i:03d}.json"
        f.write_text(json.dumps(chunk, ensure_ascii=False, indent=1) + "\n")
        files.append(f)
    return files


TAG = re.compile(r"<[^>]+>")
CODE = re.compile(r"<code>.*?</code>|\{\{.*?\}\}|\{\w+\}|https?://[^\s\"<]*[^\s\"<.,:;)]", re.S)


def check(english: str, korean: str) -> list[str]:
    """Problems that would break the page: markup, links, code or addresses changed."""
    problems = []
    tags = lambda s: sorted(re.sub(r'\s(alt|title|aria-label)="[^"]*"', "", t) for t in TAG.findall(s))
    if tags(english) != tags(korean):
        problems.append("the HTML tags or links differ from the English")
    if sorted(CODE.findall(english)) != sorted(CODE.findall(korean)):
        problems.append("code, an address or a {{placeholder}} changed")
    if not korean.strip():
        problems.append("empty")
    return problems


def import_files(files: list[Path]) -> tuple[int, list[str]]:
    english, ko = load("en"), load("ko")
    errors, added, stale = [], {}, []
    for f in files:
        try:
            data = json.loads(f.read_text())
        except ValueError as e:
            errors.append(f"{f.name}: not valid JSON ({e})")
            continue
        for k, v in data.items():
            if k not in english:
                stale.append(k)  # its English changed since the export; the new text comes in the next export
            elif not isinstance(v, str):
                errors.append(f"{f.name}: {k} is not text")
            else:
                errors += [f"{f.name}: {k}: {p}" for p in check(english[k], v)]
                added[k] = v
    if not errors:
        ko.update(added)
        (I18N / "ko.json").write_text(json.dumps(dict(sorted(ko.items())), ensure_ascii=False, indent=1) + "\n")
    if stale:
        print(f"skipped {len(stale)} entries whose English has changed since the export")
    return len(added), errors


if __name__ == "__main__":
    if sys.argv[1:2] == ["export"]:
        for f in export(Path(sys.argv[2])):
            print(f)
    elif sys.argv[1:2] == ["import"]:
        n, errors = import_files([Path(a) for a in sys.argv[2:]])
        print("\n".join(errors) or f"added {n} entries; now run python3 scripts/build_i18n.py")
        sys.exit(1 if errors else 0)
    else:
        written = build()
        print(f"wrote {len(written)} files")

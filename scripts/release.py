"""Release-day switches, kept in one file: release.toml.

    python scripts/release.py check    # do all marked pages match release.toml? (CI runs this)
    python scripts/release.py apply    # make them match
    python scripts/release.py list     # every marked block, with its condition and on/off

Pages mark what changes on release day with blocks. In HTML and Markdown:

    <!-- release:if repo_public -->            shown: the block's lines are live
    <a href="https://github.com/...">GitHub</a>
    <!-- release:end -->

    <!-- release:if repo_public (off)          hidden: the same lines inside one comment
    <a href="https://github.com/...">GitHub</a>
    release:end -->

In the app's Jinja templates (app/templates/) the same blocks use {# ... #} instead of
<!-- ... -->, so nothing shows in the page source. A condition is a key of release.toml
(on when true or a non-empty string) or `not KEY`.

Inside a block, {{KEY}} is replaced by that value when the block is shown. The value is
written into the block's first line (`| KEY=value`), so hiding the block again restores
{{KEY}} exactly.

Anything that isn't a block (version numbers in pyproject.toml, the CHANGELOG heading)
is checked, not rewritten: `check` says what to change by hand.
"""
from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "release.toml"
FILES = ["README.md", "SECURITY.md", "CHANGELOG.md", "docs/*.md", "site/*.html", "app/templates/*.html"]

HTML = ("<!--", "-->")
JINJA = ("{#", "#}")


def syntax(path: Path) -> tuple[str, str]:
    return JINJA if "templates" in path.parts else HTML


def load_config(path: Path = CONFIG) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def truthy(cfg: dict, cond: str) -> bool:
    neg = cond.startswith("not ")
    key = cond[4:].strip() if neg else cond.strip()
    if key not in cfg:
        raise ValueError(f"unknown release.toml key {key!r}")
    v = bool(cfg[key])
    return not v if neg else v


@dataclass
class Block:
    path: Path
    line: int
    cond: str
    on: bool
    start: int  # character offsets of the whole block in the file
    end: int
    body: str   # the block's lines, as written in its hidden form (with {{KEY}} placeholders)


def _patterns(open_: str, close: str):
    o, c = re.escape(open_), re.escape(close)
    # Shown: <!-- release:if COND | k=v --> BODY <!-- release:end -->
    shown = re.compile(rf"{o} release:if (?P<cond>[a-z_ ]+?)(?P<vals>(?: \| [a-z_]+=[^\s]*)*) {c}\n"
                       rf"(?P<body>.*?)^[ \t]*{o} release:end {c}", re.S | re.M)
    # Hidden: <!-- release:if COND (off) BODY release:end -->
    hidden = re.compile(rf"{o} release:if (?P<cond>[a-z_ ]+?) \(off\)\n(?P<body>.*?)^[ \t]*release:end {c}",
                        re.S | re.M)
    return shown, hidden


def blocks(path: Path, text: str) -> list[Block]:
    open_, close = syntax(path)
    shown, hidden = _patterns(open_, close)
    out = []
    for m in shown.finditer(text):
        body = m["body"]
        for kv in filter(None, m["vals"].split(" | ")):
            k, _, v = kv.partition("=")
            if v:
                body = body.replace(v, "{{" + k + "}}")
        out.append(Block(path, text.count("\n", 0, m.start()) + 1, m["cond"], True, m.start(), m.end(), body))
    for m in hidden.finditer(text):
        out.append(Block(path, text.count("\n", 0, m.start()) + 1, m["cond"], False, m.start(), m.end(), m["body"]))
    out.sort(key=lambda b: b.start)
    for a, b in zip(out, out[1:]):
        if b.start < a.end:
            raise ValueError(f"{path}:{b.line}: blocks overlap or nest")
    # Every marker must belong to a block (a typo would otherwise be skipped silently).
    n_markers = len(re.findall(rf"{re.escape(open_)} release:if ", text))
    if n_markers != len(out):
        raise ValueError(f"{path}: {n_markers} 'release:if' markers but {len(out)} well-formed blocks")
    return out


def render(block: Block, cfg: dict, on: bool, indent: str) -> str:
    open_, close = syntax(block.path)
    if not on:
        if close in block.body:
            raise ValueError(f"{block.path}:{block.line}: a hidden block can't contain {close!r}")
        return f"{open_} release:if {block.cond} (off)\n{block.body}{indent}release:end {close}"
    keys = sorted(set(re.findall(r"\{\{([a-z_]+)\}\}", block.body)))
    body = block.body
    vals = ""
    for k in keys:
        v = str(cfg.get(k, ""))
        if not v or re.search(r"\s", v):
            raise ValueError(f"{block.path}:{block.line}: {{{{{k}}}}} needs a value without spaces in release.toml")
        body = body.replace("{{" + k + "}}", v)
        vals += f" | {k}={v}"
    return f"{open_} release:if {block.cond}{vals} {close}\n{body}{indent}{open_} release:end {close}"


def files() -> list[Path]:
    seen = []
    for pattern in FILES:
        seen += sorted(ROOT.glob(pattern))
    return seen


def plan(cfg: dict) -> dict[Path, tuple[str, str, list[Block]]]:
    """{path: (current text, wanted text, blocks)} for every marked file."""
    out = {}
    for path in files():
        text = path.read_text(encoding="utf-8")
        bs = blocks(path, text)
        if not bs:
            continue
        new, pos = [], 0
        for b in bs:
            want = truthy(cfg, b.cond)
            line_start = text.rfind("\n", 0, b.start) + 1
            indent = re.match(r"[ \t]*", text[line_start:b.start])[0]
            new += [text[pos:b.start], render(b, cfg, want, indent)]
            pos = b.end
        new.append(text[pos:])
        out[path] = (text, "".join(new), bs)
    return out


def other_checks(cfg: dict) -> list[str]:
    """Things outside blocks that must agree with release.toml."""
    problems = []
    version = cfg["version"]
    py = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if py != version:
        problems.append(f"pyproject.toml has version {py}, release.toml has {version}")
    changelog = (ROOT / "CHANGELOG.md").read_text()
    if cfg["released"]:
        date = cfg.get("release_date", "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            problems.append("released = true needs release_date = \"YYYY-MM-DD\" in release.toml")
        elif f"## {version} ({date})" not in changelog:
            problems.append(f"CHANGELOG.md needs the heading '## {version} ({date})'")
    elif f"## {version} (not yet released)" not in changelog:
        problems.append(f"CHANGELOG.md should still say '## {version} (not yet released)'")
    if cfg["railway_template"] and not cfg["repo_public"]:
        problems.append("the Railway button needs repo_public = true (a template can't build a private repo)")
    if cfg["image_public"] and not cfg["released"]:
        problems.append("image_public = true before released = true: the image is published by the release tag")
    return problems


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "check"
    cfg = load_config()
    try:
        p = plan(cfg)
    except ValueError as e:
        print(e)
        return 1
    if cmd == "list":
        for path, (_, _, bs) in p.items():
            for b in bs:
                print(f"{path.relative_to(ROOT)}:{b.line}  {'shown ' if b.on else 'hidden'}  if {b.cond}")
        return 0
    stale = [path for path, (old, new, _) in p.items() if old != new]
    if cmd == "apply":
        for path in stale:
            path.write_text(p[path][1], encoding="utf-8")
            print(f"updated {path.relative_to(ROOT)}")
        if not stale:
            print("every marked page already matches release.toml")
        for problem in other_checks(cfg):
            print(f"still to do by hand: {problem}")
        return 0
    if cmd == "check":
        problems = [f"{path.relative_to(ROOT)} doesn't match release.toml (run: python scripts/release.py apply)"
                    for path in stale] + other_checks(cfg)
        for problem in problems:
            print(problem)
        if not problems:
            n = sum(len(bs) for _, _, bs in p.values())
            print(f"ok: {n} blocks in {len(p)} files match release.toml")
        return 1 if problems else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

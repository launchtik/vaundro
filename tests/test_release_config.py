"""release.toml and scripts/release.py: every marked block matches, and switching is reversible."""
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release.py"


def run(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "scripts" / "release.py"), *args],
                          cwd=root, capture_output=True, text=True)


def test_pages_match_release_toml():
    r = run(ROOT, "check")
    assert r.returncode == 0, r.stdout + r.stderr


def copy(tmp_path: Path) -> Path:
    dst = tmp_path / "repo"
    for name in ["release.toml", "pyproject.toml", "README.md", "SECURITY.md", "CHANGELOG.md"]:
        (dst / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, dst / name)
    for d in ["scripts", "docs", "site", "app/templates"]:
        shutil.copytree(ROOT / d, dst / d, ignore=shutil.ignore_patterns("*.png", "*.gif", "*.mp4", "fonts", "img"))
    return dst


def set_values(root: Path, **values):
    text = (root / "release.toml").read_text()
    lines = []
    for line in text.splitlines():
        key = line.split("=", 1)[0].strip()
        if key in values and not line.startswith("#"):
            v = values[key]
            line = f"{key} = {'true' if v is True else 'false' if v is False else repr(v).replace(chr(39), chr(34))}"
        lines.append(line)
    (root / "release.toml").write_text("\n".join(lines) + "\n")


def snapshot(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): p.read_text() for p in root.rglob("*")
            if p.is_file() and p.suffix in (".html", ".md")}


KEYS = ("released", "release_date", "repo_public", "image_public", "railway_template", "analytics")


def test_release_day_switch_and_back(tmp_path):
    repo = copy(tmp_path)
    before = snapshot(repo)
    original = {k: tomllib.loads((repo / "release.toml").read_text())[k] for k in KEYS}
    set_values(repo, released=True, release_date="2027-01-12", repo_public=True, image_public=True,
               railway_template="abc123", analytics=True)
    assert run(repo, "apply").returncode == 0
    assert run(repo, "check").returncode == 0
    index = (repo / "site/index.html").read_text()
    assert 'href="https://github.com/launchtik/vaundro#quick-start-docker">Self-host for free</a>' in index
    assert "railway.com/new/template/abc123" in index and "{{" not in index.replace("{{ ", "")
    assert '<meta name="vaundro-counter" content="https://demo.vaundro.com/e">' in index
    assert "## 0.1.0 (2027-01-12)" in (repo / "CHANGELOG.md").read_text()
    assert "Install {{ app_name }} on your own server" in (repo / "app/templates/base.html").read_text()
    assert "Cloudflare Web Analytics" in (repo / "site/privacy.html").read_text()
    # everything off
    set_values(repo, released=False, release_date="", repo_public=False, image_public=False,
               railway_template="", analytics=False)
    assert run(repo, "apply").returncode == 0
    assert run(repo, "check").returncode == 0
    assert "## 0.1.0 (not yet released)" in (repo / "CHANGELOG.md").read_text()
    # and back to what release.toml said: every file is byte for byte what it was
    set_values(repo, **original)
    assert run(repo, "apply").returncode == 0
    assert snapshot(repo) == before


def test_check_catches_hand_edits_and_mismatches(tmp_path):
    repo = copy(tmp_path)
    current = tomllib.loads((repo / "release.toml").read_text())["repo_public"]
    set_values(repo, repo_public=not current)  # changed, but apply not run
    r = run(repo, "check")
    assert r.returncode == 1 and "doesn't match release.toml" in r.stdout
    set_values(repo, repo_public=False, railway_template="abc123")
    run(repo, "apply")
    r = run(repo, "check")
    assert r.returncode == 1 and "needs repo_public = true" in r.stdout
    set_values(repo, railway_template="", released=True, release_date="")
    run(repo, "apply")
    r = run(repo, "check")
    assert r.returncode == 1 and "release_date" in r.stdout


def test_broken_marker_is_an_error(tmp_path):
    repo = copy(tmp_path)
    page = repo / "site/about.html"
    page.write_text(page.read_text().replace("release:end -->", "release:ned -->", 1))
    r = run(repo, "check")
    assert r.returncode != 0 and "well-formed" in (r.stdout + r.stderr)

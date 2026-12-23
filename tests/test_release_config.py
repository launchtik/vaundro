"""release.toml and scripts/release.py: every marked block matches, and switching is reversible."""
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = tomllib.loads((ROOT / "release.toml").read_text())["version"]
SCRIPT = ROOT / "scripts" / "release.py"


def run(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "scripts" / "release.py"), *args],
                          cwd=root, capture_output=True, text=True)


def test_pages_match_release_toml():
    r = run(ROOT, "check")
    assert r.returncode == 0, r.stdout + r.stderr


def copy(tmp_path: Path) -> Path:
    dst = tmp_path / "repo"
    for name in ["release.toml", "pyproject.toml", "server.json", "README.md", "SECURITY.md", "CHANGELOG.md"]:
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
    visible = re.sub(r"<!--.*?-->", "", index, flags=re.S)  # filled-in blocks keep their template in a comment
    assert "railway.com/new/template/abc123" in visible and "{{" not in visible.replace("{{ ", "")
    assert '<meta name="vaundro-counter" content="https://demo.vaundro.com/e">' in index
    assert f"## {VERSION} (2027-01-12)" in (repo / "CHANGELOG.md").read_text()
    assert '<a href="https://vaundro.com/get">Get {{ app_name }} for your team</a>' in (repo / "app/templates/base.html").read_text()
    assert "Cloudflare Web Analytics" in (repo / "site/privacy.html").read_text()
    # everything off
    set_values(repo, released=False, release_date="", repo_public=False, image_public=False,
               railway_template="", analytics=False)
    assert run(repo, "apply").returncode == 0
    assert run(repo, "check").returncode == 0
    assert f"## {VERSION} (not yet released)" in (repo / "CHANGELOG.md").read_text()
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


def test_round_trip_when_a_value_also_appears_elsewhere_in_the_block(tmp_path):
    # QC M4: hiding a block used to turn every occurrence of the value back into {{KEY}}, so
    # utm_campaign=vaundro or https://railway.com/... were corrupted.
    repo = copy(tmp_path)
    before = snapshot(repo)
    start = tomllib.loads((repo / "release.toml").read_text())
    public, original = start["repo_public"], start["railway_template"]
    for template in ["vaundro", "railway", "com", "https"]:
        set_values(repo, repo_public=True, railway_template=template)
        assert run(repo, "apply").returncode == 0
        assert run(repo, "check").returncode == 0
        readme = (repo / "README.md").read_text()
        assert (f"](https://railway.com/new/template/{template}?utm_medium=integration&utm_source=button"
                "&utm_campaign=vaundro)") in readme
        set_values(repo, repo_public=public, railway_template=original)
        assert run(repo, "apply").returncode == 0
        assert run(repo, "check").returncode == 0
        assert snapshot(repo) == before, template


def test_changing_a_value_while_shown(tmp_path):
    repo = copy(tmp_path)
    before = snapshot(repo)
    start = tomllib.loads((repo / "release.toml").read_text())
    public, original = start["repo_public"], start["railway_template"]
    set_values(repo, repo_public=True, railway_template="abc")
    run(repo, "apply")
    set_values(repo, railway_template="xyz")
    assert run(repo, "check").returncode == 1
    assert run(repo, "apply").returncode == 0
    index = (repo / "site/index.html").read_text()
    assert "railway.com/new/template/xyz" in index and "railway.com/new/template/abc" not in index
    set_values(repo, repo_public=public, railway_template=original)
    run(repo, "apply")
    assert snapshot(repo) == before


def test_hand_edit_of_a_filled_in_block_is_caught(tmp_path):
    repo = copy(tmp_path)
    set_values(repo, repo_public=True)
    run(repo, "apply")
    page = repo / "site/index.html"
    edited = page.read_text().replace(">View on GitHub</a>\n          <!-- release:end", ">See it on GitHub</a>\n"
                                      "          <!-- release:end", 1)
    assert edited != page.read_text()
    page.write_text(edited)
    r = run(repo, "check")
    assert r.returncode == 1 and "changed by hand" in r.stdout
    # apply refuses too, rather than overwrite the edit with the template
    r = run(repo, "apply")
    assert r.returncode == 1 and "changed by hand" in r.stdout
    assert page.read_text() == edited


def test_paid_plans_switch(tmp_path):
    from app.billing import PLANS, TRIAL

    repo = copy(tmp_path)
    before = snapshot(repo)
    original = tomllib.loads((repo / "release.toml").read_text())["paid_plans"]

    def visible(name):
        return re.sub(r"<!--.*?-->", "", (repo / "site" / name).read_text(), flags=re.S)

    for enabled in (False, True, original):
        set_values(repo, paid_plans=enabled)
        assert run(repo, "apply").returncode == 0
        result = run(repo, "check")
        assert result.returncode == 0, result.stdout
        index = visible("index.html")
        pricing = index.split('id="pricing"', 1)[1].split("</section>", 1)[0]
        signup = 'href="https://app.vaundro.com/signup">Start free trial</a>'
        contact = 'href="mailto:hello@vaundro.com">Contact us</a>'
        for page in (index, visible("dovetail-alternative.html"), visible("vs-condens-aurelius.html"),
                     visible("vs-marvin.html")):
            assert (signup in page) == enabled
            assert '#waitlist">Join' not in page
        assert 'id="waitlist-form"' not in index
        assert "set before launch" not in pricing
        assert (contact in pricing) == enabled
        if enabled:
            cards = re.split(r'<div class="plan(?: featured)?">', pricing)
            _, _, starter, team, business = cards
            assert signup in starter and signup in team and contact in business
            assert re.search(r'<div class="plan featured">\s*<h3>Team</h3>', pricing)
            assert "Recommended" in team
            row = pricing.split("Recording transcription</th>")[1].split("</tr>")[0]
            assert re.findall(r">(\d+) hours a month</td>", row) == [
                str(PLANS[key].transcription_hours) for key in ("starter", "team", "business")
            ]
            assert f"trial includes {TRIAL.transcription_hours} hours" in index
            assert "Planned" in pricing.split("Single sign-on</th>")[1].split("</tr>")[0]
        else:
            assert pricing.count('href="https://demo.vaundro.com/">Try the demo') == 3
    assert snapshot(repo) == before


def test_business_checkout_switch(tmp_path):
    """Business's site button: demo before paid plans, then Contact us, then Start free trial (step 81)."""
    repo = copy(tmp_path)
    before = snapshot(repo)
    original = tomllib.loads((repo / "release.toml").read_text())
    signup = 'href="https://app.vaundro.com/signup">Start free trial</a>'
    contact = 'href="mailto:hello@vaundro.com">Contact us</a>'
    for paid, biz, want in ((False, True, "demo.vaundro.com"), (True, False, contact), (True, True, signup),
                            (original["paid_plans"], original["business_checkout"], None)):
        set_values(repo, paid_plans=paid, business_checkout=biz)
        assert run(repo, "apply").returncode == 0
        assert run(repo, "check").returncode == 0
        if want:
            index = re.sub(r"<!--.*?-->", "", (repo / "site" / "index.html").read_text(), flags=re.S)
            business = index.split("<h3>Business</h3>", 1)[1].split("</div>\n      </div>", 1)[0]
            assert want in business and (contact in business) == (want == contact)
    assert snapshot(repo) == before

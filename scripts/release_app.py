"""Release to app.vaundro.com: fast-forward the `live` branch to a commit on `main` (docs/releases.md).

    python3 scripts/release_app.py                # the newest commit on main
    python3 scripts/release_app.py 50e59c6        # a given commit on main
    python3 scripts/release_app.py --dry-run      # check and show what would go out, change nothing

Railway deploys app.vaundro.com and the transcription worker from `live`, so moving it is the release.
Refuses unless the commit is on main, `live` can move to it without losing anything (fast-forward only)
and the `tests` workflow passed on that commit. Checks with the GitHub CLI (`gh api`), then moves the branch
with a plain `git push` from this clone (never forced, so git itself refuses anything but a fast-forward).
Run it inside a clone of the repository. Standard library only.
"""
import argparse
import json
import subprocess
import sys

REPO = "launchtik/vaundro"
BRANCH = "live"


def gh(path: str, *args: str):
    out = subprocess.run(["gh", "api", path, *args], check=True, capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else None


def problems(release_to_target: str, target_to_main: str, test_conclusions: list[str]) -> list[str]:
    """Why this release can't go ahead; empty when it can.

    release_to_target: GitHub's compare status from `live` to the commit ("ahead" = fast-forward).
    target_to_main: compare status from the commit to `main` ("ahead" or "identical" = the commit is on main).
    test_conclusions: conclusions of the `tests` workflow runs on that commit.
    """
    found = []
    if target_to_main not in ("ahead", "identical"):
        found.append("the commit is not on main: release only what main already has")
    if release_to_target == "identical":
        found.append("live is already at this commit: nothing to release")
    elif release_to_target != "ahead":
        found.append(f"live can't fast-forward to this commit (compare says {release_to_target!r}): "
                     "live has commits main doesn't. Merge live into main first (docs/releases.md#hotfix)")
    if "success" not in test_conclusions:
        found.append("the tests workflow hasn't passed on this commit yet"
                     + (f" ({', '.join(c or 'running' for c in test_conclusions)})" if test_conclusions else
                        " (no run found)"))
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("commit", nargs="?", help="commit on main (default: the newest)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    sha = gh(f"repos/{REPO}/commits/{a.commit or 'main'}")["sha"]
    to_target = gh(f"repos/{REPO}/compare/{BRANCH}...{sha}")
    to_main = gh(f"repos/{REPO}/compare/{sha}...main")
    runs = gh(f"repos/{REPO}/actions/workflows/tests.yml/runs?head_sha={sha}&per_page=20")["workflow_runs"]

    commits = to_target.get("commits", [])
    print(f"Release {sha[:7]} to app.vaundro.com: {len(commits)} commit(s) since the last release")
    for c in commits:
        print("  -", c["commit"]["message"].splitlines()[0])
    if any(f["filename"].startswith("migrations/") for f in to_target.get("files", [])):
        print("  Has a database migration: after it, Railway's Redeploy of an older release won't start "
              "(the database is ahead of the code). Fix forward instead.")

    found = problems(to_target["status"], to_main["status"], [r["conclusion"] for r in runs])
    if found:
        print("Not released:\n" + "\n".join(f"  - {p}" for p in found))
        return 1
    if a.dry_run:
        print("Dry run: nothing changed.")
        return 0
    subprocess.run(["git", "fetch", "--quiet", "--depth=50", "origin", "main"], check=True)
    subprocess.run(["git", "push", "origin", f"{sha}:refs/heads/{BRANCH}"], check=True)
    print(f"live is now {sha[:7]}. Railway waits for the tests on it, then deploys the app and the worker.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""scripts/release_app.py: release only a tested commit on main, and only as a fast-forward."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("release_app", Path(__file__).resolve().parent.parent / "scripts" / "release_app.py")
release_app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_app)
problems = release_app.problems


def test_a_tested_commit_on_main_ahead_of_release_goes_out():
    assert problems("ahead", "ahead", ["failure", "success"]) == []
    assert problems("ahead", "identical", ["success"]) == []


def test_refusals():
    assert "not on main" in problems("ahead", "diverged", ["success"])[0]
    assert "nothing to release" in problems("identical", "identical", ["success"])[0]
    assert "fast-forward" in problems("diverged", "ahead", ["success"])[0]
    assert "behind" not in " ".join(problems("ahead", "ahead", ["success"]))
    assert "fast-forward" in problems("behind", "ahead", ["success"])[0]  # would move release backwards
    assert "no run found" in problems("ahead", "ahead", [])[0]
    assert "running" in problems("ahead", "ahead", [None])[0]
    assert "failure" in problems("ahead", "ahead", ["failure"])[0]

"""CI reuse requires an exact tested tree and a tightly bounded version change."""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

import pytest

REPO = "demo/wade"
BASE, HEAD, MERGE = "a" * 40, "b" * 40, "c" * 40


@pytest.fixture
def ci(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_reuse.py"
    spec = importlib.util.spec_from_file_location("ci_reuse", path)
    assert spec and spec.loader
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    return script


@pytest.mark.parametrize(
    "change",
    [
        "verified",
        "missing",
        "ambiguous",
        "different merge",
        "other repository",
        "stale base",
        "stale head",
        "failed",
        "running",
        "older success",
        "different workflow",
        "push",
        "unmarked",
        "other PR",
        "wrong parents",
        "different tree",
        "API unavailable",
    ],
)
def test_only_successful_ci_for_the_tested_tree(ci: ModuleType, change: str) -> None:
    commit, tree = "d" * 40, "e" * 40
    pr = {
        "merged_at": "2026-12-29T00:00:00Z",
        "merge_commit_sha": HEAD if change == "different merge" else commit,
        "number": 5,
        "base": {"ref": "main", "sha": BASE, "repo": {"full_name": REPO}},
        "head": {"sha": HEAD, "repo": {"full_name": REPO}},
    }
    run = {
        "display_title": {"unmarked": "CI", "other PR": f"CI #6 at {MERGE}"}.get(
            change, f"CI #5 at {MERGE}"
        ),
        "event": "push" if change == "push" else "pull_request",
        "head_sha": BASE if change == "stale head" else HEAD,
        "head_repository": {
            "full_name": "elsewhere/wade" if change == "other repository" else REPO
        },
        "path": "other" if change == "different workflow" else ".github/workflows/ci.yml",
        "conclusion": {"failed": "failure", "running": None}.get(change, "success"),
    }
    runs = [run]
    if change == "older success":
        runs.insert(0, dict(run, conclusion="cancelled"))
    data = {
        f"commits/{commit}/pulls": [pr] * {"ambiguous": 2, "missing": 0}.get(change, 1),
        f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={HEAD}": {
            "workflow_runs": runs
        },
        f"git/commits/{MERGE}": {
            "sha": MERGE,
            "tree": {"sha": "f" * 40 if change == "different tree" else tree},
            "parents": [{"sha": BASE}, {"sha": MERGE if change == "wrong parents" else HEAD}],
        },
    }
    ci.git = Mock(
        side_effect=[
            commit.encode(),
            b"wrong" if change == "stale base" else BASE.encode(),
            tree.encode(),
        ]
    )
    ci.api = Mock(side_effect=OSError() if change == "API unavailable" else data.__getitem__)
    assert ci.reuse("tag") is (change == "verified")


def test_release_pr_checks_actual_git_content(
    ci: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], text=True).strip()

    def write(version: str) -> None:
        package = f'name = "wade-cli"\nversion = "{version}"\n'
        Path("pyproject.toml").write_text("[project]\n" + package)
        Path("uv.lock").write_text("[[package]]\n" + package + 'source = { editable = "." }\n')
        Path("src/wade/__init__.py").write_text(f'__version__ = "{version}"  # release\n')
        Path(".release-please-manifest.json").write_text('{".":"' + version + '"}\n')
        Path("CHANGELOG.md").write_text(f"## {version}\n")

    git("init", "-b", "main")
    git("config", "user.email", "test@example.org")
    git("config", "user.name", "Test")
    Path("src/wade").mkdir(parents=True)
    write("1.0.0")
    git("add", ".")
    git("commit", "-m", "feat: code")
    base = git("rev-parse", "HEAD")
    monkeypatch.setenv("BASE_SHA", base)
    git("switch", "-c", "release")
    write("1.1.0")
    git("commit", "-am", "chore: version")
    git("switch", "main")
    git("merge", "--no-ff", "-m", "Test merge", "release")
    ci.tested = Mock(return_value=True)
    assert ci.reuse("release-pr")
    ci.tested.assert_called_once_with(base)
    ci.tested.return_value = False
    assert not ci.reuse("release-pr")
    ci.tested.return_value = True
    monkeypatch.setenv("BASE_SHA", HEAD)
    assert not ci.reuse("release-pr")
    monkeypatch.setenv("BASE_SHA", base)
    for name, extra in [
        ("uv.lock", '[[package]]\nname = "dependency"\nversion = "2.0.0"\n'),
        ("src/wade/__init__.py", "print('new code')\n"),
        ("pyproject.toml", 'dependencies = ["something"]\n'),
        ("new.py", "print('new file')\n"),
    ]:
        write("1.1.0")
        with Path(name).open("a") as stream:
            stream.write(extra)
        git("add", ".")
        git("commit", "--amend", "--no-edit")
        assert not ci.reuse("release-pr")

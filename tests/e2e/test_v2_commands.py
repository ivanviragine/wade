"""Installed entry points must resolve the same project and never start an old runner."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.integration.delivery_project import git, make_project

pytestmark = [pytest.mark.e2e_docker, pytest.mark.contract]


@pytest.fixture
def project(tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "150")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    return make_project(tmp_git_repo, monkeypatch)


def run(root: Path, *args: str, code: int = 0) -> str:
    result = subprocess.run(
        ["wade", *args], cwd=root, text=True, capture_output=True, timeout=30, input=""
    )
    assert result.returncode == code, (args, result.stdout, result.stderr)
    return result.stdout if not code else result.stdout + result.stderr


def test_draft_init_keeps_existing_work_untouched(tmp_git_repo: Path) -> None:
    root = tmp_git_repo
    before = git(root, "rev-parse", "HEAD")
    (root / "AGENTS.md").write_text("Local instructions.\n")
    assert (
        "draft"
        in run(
            root,
            "init",
            "--yes",
            "--ai",
            "claude",
            "--provider",
            "markdown",
            "--base",
            "team/changes",
        ).lower()
    )
    settings = (root / ".wade.yml").read_text()
    assert "version: 3" in settings and "base_branch: team/changes" in settings
    assert "VALID_CONFIG" in run(root, "check-config")
    assert (root / "AGENTS.md").read_text() == "Local instructions.\n"
    assert git(root, "rev-parse", "HEAD") == before
    assert not (root / ".wade/session").exists()
    (root / ".wade.yml").write_text("version: 2\n")
    run(root, "init", "--yes", code=1)
    assert "INVALID_CONFIG" in run(root, "check-config", code=3)
    assert (root / ".wade.yml").read_text() == "version: 2\n"


def test_shortcut_previews_the_same_task_without_creating_a_checkout(project: Path) -> None:
    before = git(project, "worktree", "list", "--porcelain")
    result = json.loads(run(project, "42", "--preview", "--json"))
    explicit = json.loads(run(project, "implement", "42", "--json"))
    verbose = json.loads(run(project, "--verbose", "42", "--preview", "--json"))
    assert result["key"] == explicit["key"] == verbose["key"]
    assert result["key"]["task_id"] == "42" and result["target"]["base"] == "integration"
    assert result["recipe"] == explicit["recipe"]
    assert git(project, "worktree", "list", "--porcelain") == before
    assert not (project / ".wade/session").exists()


def test_only_the_current_workflow_is_available(project: Path) -> None:
    commands = run(project, "--help")
    for command in ("today", "park", "resume", "plan", "implement", "feedback", "stats", "ui"):
        assert command in commands
    for command in ("implementation-session", "plan-session", "implement-batch", "deps-session"):
        assert command not in commands
        run(project, command, "--help", code=2)
    assert "--permission-mode" not in run(project, "implement", "--help")


def test_config_and_method_checks_use_their_distinct_sources(project: Path) -> None:
    assert "VALID_CONFIG" in run(project, "check-config")
    assert "project:implement-test" in run(project, "skills", "list")
    assert "writer" in run(project, "skills", "check")
    path = project / ".wade.yml"
    path.write_text("version: 2\n")
    error = run(project, "check-config", code=3)
    assert f"INVALID_CONFIG\npath={path}\n" in error and "version: 3" in error
    assert path.read_text() == "version: 2\n"
    local = project / "local.yml"
    path.rename(local)
    path.symlink_to(local)
    for args in (("check-config",), ("knowledge", "status")):
        assert "regular file" in run(project, *args, code=3 if args[0] == "check-config" else 1)
    local.unlink()
    assert "regular file" in run(project, "check-config", code=3)
    path.unlink()
    assert "CONFIG_NOT_FOUND" in run(project, "check-config", code=1)


def test_checkout_navigation_uses_exact_paths_and_branches(project: Path) -> None:
    linked = project.parent / "linked task"
    git(project, "worktree", "add", "-b", "develop/topic", str(linked))
    listed = json.loads(run(project, "worktree", "list", "--json"))
    assert {row["path"] for row in listed} == {str(project), str(linked)}
    assert run(project, "cd", "develop/topic").strip() == str(linked)
    assert run(linked, "worktree", "cd", "trunk").strip() == str(project)
    run(project, "cd", "topic", code=1)
    run(project, "worktree", "remove", "develop/topic", code=1)
    assert linked.is_dir()


def test_navigation_ignores_inherited_git_dir(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = project.parent / "different"
    git(project, "clone", str(project), str(other))
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    assert run(project, "cd", "trunk").strip() == str(project)


def test_unicode_checkout(project: Path) -> None:
    linked = project.parent / "café\u2028side notes"
    git(project, "worktree", "add", "-b", "side", str(linked))
    assert run(project, "cd", "side").strip() == str(linked)


def test_damaged_history_does_not_hide_git_checkouts(project: Path) -> None:
    directory = project / ".git/.wade/delivery/runs"
    directory.mkdir(parents=True)
    (directory / ("a" * 32 + ".json")).write_text("{")
    assert run(project, "cd", "trunk").strip() == str(project)
    listing = json.loads(run(project, "worktree", "list", "--json"))
    assert listing[0]["path"] == str(project) and listing[0]["history_unavailable"]
    assert "history is unreadable" in run(project, "worktree", "remove", "trunk", code=1)


def test_configuration_stops_at_repository_boundary(project: Path) -> None:
    child = project / "nested"
    child.mkdir()
    git(child, "init", "-b", "nested")
    assert "CONFIG_NOT_FOUND" in run(child, "check-config", code=1)
    assert "No project file" in run(child, "knowledge", "status", code=1)


def test_invalid_user_path_is_a_cli_error(project: Path) -> None:
    path = "~absent-wade-user/body.md"
    for args in (["create", "--title", "New", "--body-file"], ["update", "42", "--plan-file"]):
        message = run(project, "task", *args, path, code=1)
        assert "Traceback" not in message and path in message

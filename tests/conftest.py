"""Shared test fixtures for wade test suite."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from wade.utils.runtime_env import CODEX_IDENTITY_ENV_VARS, SANDBOX_SIGNAL_ENV_VARS


@pytest.fixture(autouse=True)
def _isolate_crossby_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    state = str(tmp_path_factory.getbasetemp() / "crossby-state")
    monkeypatch.setenv("XDG_STATE_HOME", state)
    monkeypatch.setenv("LOCALAPPDATA", state)


@pytest.fixture(autouse=True)
def _isolate_trackers(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Only explicit live tests can use the developer's tracker credentials."""
    if request.path.is_relative_to(Path(__file__).parent / "live"):
        return
    for name in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "CLICKUP_API_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path_factory.getbasetemp() / "gh"))
    monkeypatch.setenv("GH_PROMPT_DISABLED", "1")


@pytest.fixture(autouse=True)
def _neutral_sandbox_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    """Assess the parent runtime as ``UNKNOWN`` unless a test says otherwise.

    ``utils.runtime_env`` reads real environment variables, so a suite run from
    *inside* a sandboxed Codex session would otherwise see a genuine
    ``SANDBOXED`` verdict and take relaunch branches the test never asked for.
    Codex's managed runtime exports session/thread identity markers even when it
    omits the older ``CODEX_CLI`` marker, so clear that one runtime's real-process
    markers too. Tests that need an enclosing parent set their own marker.
    """
    for name in SANDBOX_SIGNAL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    for name in CODEX_IDENTITY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def cli_project(tmp_wade_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the old CLI dispatch in its own project, independent of the caller."""
    monkeypatch.chdir(tmp_wade_project)


@pytest.fixture
def tmp_git_repo(tmp_path: Path) -> Path:
    """Create a temporary git repository with an initial commit.

    Returns the path to the repo root.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    # Create initial commit so HEAD exists
    readme = repo / "README.md"
    readme.write_text("# Test Repo\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    return repo


@pytest.fixture
def tmp_wade_project(tmp_git_repo: Path) -> Path:
    """Create a temporary git repo with a .wade.yml config file.

    Returns the path to the repo root.
    """
    config = tmp_git_repo / ".wade.yml"
    config.write_text(
        """\
version: 2

project:
  main_branch: main
  issue_label: feature-plan
  worktrees_dir: ../.worktrees
  branch_prefix: feat
  merge_strategy: PR

ai:
  default_tool: claude
"""
    )
    return tmp_git_repo


@pytest.fixture
def monkeypatch_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Provide monkeypatch with common env var cleanup."""
    # Clear any WADE_ env vars that might leak from the test runner's environment
    for key in list(os.environ):
        if key.startswith("WADE_"):
            monkeypatch.delenv(key, raising=False)
    return monkeypatch


@pytest.fixture
def mock_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a mock gh CLI binary that records invocations.

    Returns the path to the invocation log file.
    """
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    log_file = tmp_path / "gh_invocations.log"

    gh_script = mock_bin / "gh"
    gh_script.write_text(
        f"""\
#!/usr/bin/env bash
echo "$@" >> "{log_file}"
echo '{{"number": 1, "url": "https://github.com/test/repo/issues/1"}}'
"""
    )
    gh_script.chmod(0o755)

    # Prepend mock bin to PATH
    monkeypatch.setenv("PATH", f"{mock_bin}:{os.environ.get('PATH', '')}")

    return log_file

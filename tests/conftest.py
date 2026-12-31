"""Shared test fixtures for wade test suite."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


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
def _isolate_accounts(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test asks the developer's AI accounts for limits or notifies their desktop."""
    if request.path.is_relative_to(Path(__file__).parent / "live"):
        return
    monkeypatch.setattr("crossby.ai_tools.account_usage.read_account_usage", lambda _tools: [])
    monkeypatch.setattr("crossby.ai_tools.grok_build._model_ids", lambda *_: ())
    monkeypatch.setattr("wade.utils.desktop.notify", lambda _title, _body: False)


@pytest.fixture(autouse=True)
def _neutral_sandbox_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start host simulations outside a detected Codex session."""
    for name in (
        "CODEX_CLI",
        "CODEX_SESSION_ID",
        "CODEX_THREAD_ID",
        "CODEX_SANDBOX",
        "CODEX_SANDBOX_NETWORK_DISABLED",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session")
def _git_seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Prepare one ordinary initial commit per worker."""
    repo = tmp_path_factory.mktemp("git-seed")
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
def tmp_git_repo(tmp_path: Path, _git_seed: Path) -> Path:
    """Give the test a private working tree, object store and refs."""
    return shutil.copytree(_git_seed, tmp_path / "repo", symlinks=True)


@pytest.fixture(scope="session")
def delivery_seed(tmp_path_factory: pytest.TempPathFactory, _git_seed: Path) -> Path:
    """Prepare the delivery commits once. Never share writable refs across cases."""
    from tests.integration.delivery_project import build_project, git
    from tests.integration.test_delivery import CONFIG, URL

    seed = tmp_path_factory.mktemp("delivery")
    root = shutil.copytree(_git_seed, seed / "repo", symlinks=True)
    with pytest.MonkeyPatch.context() as env:
        env.setenv("HOME", str(seed))
        env.setenv("GIT_ALLOW_PROTOCOL", "file")
        build_project(root)
        (root / ".wade.yml").write_text(CONFIG)
        git(root, "commit", "-m", "Use checks", "--", ".wade.yml")
        git(root, "push", "origin", "HEAD:refs/heads/integration")
        git(root, "remote", "set-url", "origin", URL)
        git(seed / "origin.git", "config", "remote.origin.url", "../repo")
    return seed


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

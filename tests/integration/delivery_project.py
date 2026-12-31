"""Small, isolated delivery project and stand-in for an interactive CLI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.models.ai import AIToolID

from wade.models.continuity import PullRequestKey
from wade.models.run import Assessment
from wade.services.delivery import runtime

RULES = """version: 3
provider: {name: markdown}
project:
  base_branch: integration
  setup: [echo once >> ../setup.log]
ai: {default_tool: claude}
methods: {writer: 'project:implement-test'}
"""
TASKS = """## #42 Duplicate retries

<!-- wade
state: open
labels: complexity:easy
-->

Keep one retry per call.

## #43 Early return

<!-- wade
state: open
labels: complexity:easy
-->

Correct the early return.
"""
PR = PullRequestKey(repository="github.com/example/test", number=107)
PASS = Assessment(
    summary="One bounded retry.",
    findings=(),
    docs="not_needed",
    docs_reason="Existing API documented.",
    docs_paths=(),
    risks=(),
    covers_task=True,
)


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def build_project(root: Path) -> None:
    """Create the history and bare remote shared by the delivery scenarios."""
    (root / ".wade.yml").write_text(RULES)
    (root / "ISSUES.md").write_text(TASKS)
    method = root / ".agents/skills/implement-test/SKILL.md"
    method.parent.mkdir(parents=True)
    method.write_text("Use precise tests.")
    git(root, "add", ".")
    git(root, "commit", "-m", "Set up")
    git(root, "branch", "-M", "trunk")
    origin = root.parent / "origin.git"
    git(root, "clone", "--bare", str(root), str(origin))
    git(root, "remote", "add", "origin", str(origin))
    git(root, "push", "origin", "HEAD:refs/heads/integration")
    method.write_text("Unapproved method.")


def activate_project(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tools, state and the working directory private to one test."""
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(root.parent))
    monkeypatch.setenv("XDG_STATE_HOME", str(root.parent / "state"))
    monkeypatch.setenv("LOCALAPPDATA", str(root.parent / "state"))
    monkeypatch.setattr(runtime.AbstractAITool, "detect_installed", lambda: [AIToolID.CLAUDE])
    monkeypatch.setattr(
        api,
        "preflight",
        Mock(return_value=Mock(unmet=(), provenance=api.CliProvenance(tool=AIToolID.CLAUDE))),
    )
    monkeypatch.setattr(api, "record_usage_attempt", Mock())
    monkeypatch.setattr(api, "ask", Mock(side_effect=AssertionError("Unexpected live review")))


def make_project(tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_git_repo.resolve()
    activate_project(root, monkeypatch)
    build_project(root)
    return root


def fake_writer(root: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    # Crossby itself launches a disposable executable in the worktree. Never look
    # for the operator's CLI, user profile or network.
    directory = root.parent / "tools"
    directory.mkdir(exist_ok=True)
    tool = directory / "claude"
    tool.write_text("#!/bin/sh\nset -eu\n" + script)
    tool.chmod(0o755)
    paths = [str(directory), "/usr/bin", "/bin"]
    if sys.platform == "darwin":
        # Retain the system Git binary without restoring any personal CLI directories.
        paths.insert(1, subprocess.check_output(["/usr/bin/git", "--exec-path"], text=True).strip())
    monkeypatch.setenv("PATH", os.pathsep.join(paths))

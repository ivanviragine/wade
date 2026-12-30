"""The ClickUp tracker preserves opaque IDs and never writes GitHub issues."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.e2e._clickup_support import make_task, read_log, read_state, seed_state, write_launcher
from tests.e2e._support import (
    MockGhCli,
    _git,
    _init_origin_remote,
    _read_gh_log,
    _run,
)

pytestmark = [pytest.mark.e2e_docker, pytest.mark.contract]

OPAQUE = "abc1234"
CLICKUP_CONFIG = """
provider:
  name: clickup
  settings:
    list_id: list-1
    team_id: team-1
    space_id: space-1
"""


class ClickUp:
    """Paths and environment for one fixture ClickUp workspace."""

    def __init__(self, tmp_path: Path) -> None:
        self.state_path = tmp_path / "clickup.json"
        self.log_path = tmp_path / "clickup.log"
        self.env = {
            "WADE_MOCK_CLICKUP_STATE": str(self.state_path),
            "WADE_MOCK_CLICKUP_LOG": str(self.log_path),
        }

    def state(self) -> dict[str, Any]:
        return read_state(self.state_path)

    def write(self, state: dict[str, Any]) -> None:
        self.state_path.write_text(json.dumps(state))

    def log(self) -> list[dict[str, Any]]:
        return read_log(self.log_path)

    def writes_to(self, task_id: str) -> list[dict[str, Any]]:
        return [
            entry
            for entry in self.log()
            if entry["method"] != "GET" and entry["parts"][2:4] == ["task", task_id]
        ]


@pytest.fixture
def clickup(e2e_repo: Path, mock_gh_cli: MockGhCli, tmp_path: Path) -> ClickUp:
    config = e2e_repo / ".wade.yml"
    config.write_text(config.read_text() + CLICKUP_CONFIG)
    _git(["add", ".wade.yml"], cwd=e2e_repo)
    _git(["commit", "-m", "test: select ClickUp"], cwd=e2e_repo)
    _init_origin_remote(e2e_repo)
    workspace = ClickUp(tmp_path)
    seed_state(workspace.state_path, {})
    write_launcher(mock_gh_cli["mock_bin"])
    return workspace


def test_launcher_runs_with_spaces_in_the_python_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "developer's tools"
    folder.mkdir()
    interpreter = folder / "python"
    interpreter.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
    interpreter.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(interpreter))
    write_launcher(folder)
    args = [str(folder / "wade"), "task", "one argument"]
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    assert result.stdout.splitlines()[-2:] == args[1:]


def _wade(args: list[str], cwd: Path, clickup: ClickUp, **env: str) -> Any:
    result = _run(args, cwd=cwd, env={**clickup.env, **env}, timeout=120)
    return result


def _ok(result: Any) -> Any:
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_list_read_and_update_do_not_coerce_or_fall_back(
    e2e_repo: Path, mock_gh_cli: MockGhCli, clickup: ClickUp
) -> None:
    tasks = {key: make_task(key, "Task " + key) for key in (OPAQUE, "0042", "42")}
    seed_state(clickup.state_path, tasks)
    listed = _ok(_wade(["task", "list", "--json"], e2e_repo, clickup))
    assert {row["number"] for row in json.loads(listed.stdout)} == set(tasks)
    for key in tasks:
        result = _ok(_wade(["task", "read", key, "--json"], e2e_repo, clickup))
        assert json.loads(result.stdout)["number"] == key
    args = ["task", "update", "0042", "--comment", "Ready to review"]
    refused = _wade(args, e2e_repo, clickup)
    assert refused.returncode and not clickup.writes_to("0042")
    _ok(_wade(args, e2e_repo, clickup, WADE_MOCK_CLICKUP_CONFIRM="yes"))
    assert [comment["id"] for comment in clickup.state()["comments"]] == ["0042"]
    assert not clickup.writes_to("42") and not _read_gh_log(mock_gh_cli["log_file"])


def test_unresolvable_task_never_creates_a_replacement(
    e2e_repo: Path, mock_gh_cli: MockGhCli, clickup: ClickUp
) -> None:
    result = _wade(
        ["task", "update", "missing", "--comment", "Hi"],
        e2e_repo,
        clickup,
        WADE_MOCK_CLICKUP_CONFIRM="yes",
    )
    assert result.returncode and all(row["method"] == "GET" for row in clickup.log())
    assert not clickup.state()["tasks"] and not _read_gh_log(mock_gh_cli["log_file"])


def test_ask_draft_targets_the_project_list_and_returns_the_native_id(
    e2e_repo: Path, mock_gh_cli: MockGhCli, clickup: ClickUp
) -> None:
    _ok(
        _wade(
            ["repo", "add", "--as", "demo", "--no-hooks"],
            e2e_repo,
            clickup,
            WADE_MOCK_CLICKUP_CONFIRM="yes",
        )
    )
    args = [
        "task",
        "create",
        "--repo",
        "demo",
        "--json",
        "--title",
        "Theme changed",
        "--body",
        "After refresh.",
    ]
    review = _ok(_wade([*args, "--preview"], e2e_repo.parent, clickup))
    draft = json.loads(review.stdout)
    assert draft["destination"] == "team-1" and draft["list_id"] == "list-1"
    assert not clickup.state()["tasks"]
    applied = _ok(_wade([*args, "--apply", draft["id"]], e2e_repo.parent, clickup))
    assert json.loads(applied.stdout)["id"] == OPAQUE
    assert list(clickup.state()["tasks"]) == [OPAQUE]
    assert draft["assignee_ids"] == [81]
    assert clickup.state()["tasks"][OPAQUE]["assignees"] == [{"id": 81}]
    update = ["task", "update", OPAQUE, "--assignee", "42,43", "--remove-assignee", "me"]
    _ok(_wade(update, e2e_repo, clickup, WADE_MOCK_CLICKUP_CONFIRM="yes"))
    assert clickup.state()["tasks"][OPAQUE]["assignees"] == [{"id": 42}, {"id": 43}]
    assert not _read_gh_log(mock_gh_cli["log_file"])

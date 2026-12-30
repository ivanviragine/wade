"""Task commands preserve provider identities including case, punctuation and leading zeros."""

from __future__ import annotations

from unittest.mock import ANY, Mock, call

import pytest
from typer.testing import CliRunner

from wade.cli.main import app
from wade.models.task_creation import Assignment
from wade.services import project_tasks, task_status


@pytest.mark.parametrize("task", ["0042", "abc123", "ABC123", "PAY-32", "01A/z"])
@pytest.mark.parametrize("repo", [None, "api"])
def test_task_arguments_survive_dispatch(
    task: str, repo: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    project = Mock()
    lookup = Mock(return_value=project)
    monkeypatch.setattr(project_tasks, "project", lookup)
    scope = ["--repo", repo] if repo is not None else []
    show = Mock()
    monkeypatch.setattr("wade.cli.task._display", show)
    read, update, deps, move = Mock(), Mock(), Mock(return_value=[]), Mock(return_value="Done")
    monkeypatch.setattr(project_tasks, "read", read)
    monkeypatch.setattr(project_tasks, "update", update)
    monkeypatch.setattr(project_tasks, "dependencies", deps)
    monkeypatch.setattr(task_status, "update", move)
    for args in (
        ["read", *scope, task],
        ["update", task, "--comment", "Hello"],
        ["update", "--assignee", "me", "--remove-assignee", "123", "--", task],
        ["deps", *scope, task, "42"],
        ["close", task],
        ["close", "--apply", "--", task],
        ["update", "--status", "In Review", "--apply", "--pr", "107", "--", task],
    ):
        result = runner.invoke(app, ["task", *args])
        assert result.exit_code == 0, result.output
    assert lookup.call_args_list == [
        call(ANY, repo=repo, extra=None),
        call(ANY, repo=None, extra=None),
        call(ANY, repo=None, extra=None),
        call(ANY, repo=repo, extra=None),
    ]
    read.assert_called_once_with(project, task)
    assert update.call_args_list == [
        call(project, task, None, "Hello", assignment=Assignment()),
        call(project, task, None, None, assignment=Assignment(add=("me",), remove=("123",))),
    ]
    deps.assert_called_once_with(project, [task, "42"])
    assert move.call_args_list == [
        call(".", task, None, apply=False, expected_pr=None),
        call(".", task, None, apply=True, expected_pr=None),
        call(".", task, "In Review", snooze=False, apply=True, dismiss=False, expected_pr=107),
    ]

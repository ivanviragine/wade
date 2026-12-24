"""GitHub task operations exercise the installed CLI with a disposable tracker."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.e2e._support import MockGhCli, _git, _read_gh_log, _run, _seed_mock_issue

pytestmark = [pytest.mark.e2e_docker, pytest.mark.contract]


@pytest.fixture
def tracker(e2e_repo: Path, mock_gh_cli: MockGhCli) -> Path:
    _git(["remote", "add", "origin", "https://github.com/test/e2e-project.git"], e2e_repo)
    _seed_mock_issue(mock_gh_cli["state_file"], 21, "Fix retry limit", "Body", labels=["urgent"])
    return e2e_repo


def test_read_list_and_approval_are_bound_to_the_same_repository(
    tracker: Path, mock_gh_cli: MockGhCli
) -> None:
    before = mock_gh_cli["state_file"].read_bytes()
    listed = _run(["task", "list", "--json"], tracker)
    assert listed.returncode == 0, listed.stderr
    assert [item["number"] for item in json.loads(listed.stdout)] == ["21"]
    result = _run(["task", "read", "21", "--json"], tracker)
    assert result.returncode == 0, result.stderr
    task = json.loads(result.stdout)
    assert task["number"] == "21" and task["title"] == "Fix retry limit"
    assert task["body"] == "Body" and task["labels"] == ["urgent"] and task["state"] == "open"
    refused = _run(["task", "update", "21", "--comment", "Hi"], tracker, input_text="y\n")
    assert refused.returncode != 0 and "separate terminal" in refused.stderr
    assert not any(
        command[:2] == ["issue", "comment"] for command in _read_gh_log(mock_gh_cli["log_file"])
    )
    assert mock_gh_cli["state_file"].read_bytes() == before


def test_create_update_and_readback(tracker: Path, mock_gh_cli: MockGhCli) -> None:
    args = ["task", "create", "--title", "New task", "--body", "Description"]
    denied = _run(args, tracker)
    assert denied.returncode and "separate terminal" in denied.stderr
    result = _run(args, tracker, confirmed=True)
    assert result.returncode == 0, result.stderr
    new = json.loads(mock_gh_cli["state_file"].read_text())["issues"]["22"]
    assert new["title"] == "New task" and new["body"] == "Description"
    (tracker / "new.md").write_text("## Plan\n\nCheck that retrying is safe.")
    result = _run(["task", "update", "22", "--plan-file", "new.md"], tracker, confirmed=True)
    assert result.returncode == 0, result.stderr
    read = _run(["task", "read", "22", "--json"], tracker)
    assert json.loads(read.stdout)["body"] == (tracker / "new.md").read_text()
    for args in _read_gh_log(mock_gh_cli["log_file"]):
        if args[0] == "issue":
            assert args[args.index("--repo") + 1] == "github.com/test/e2e-project"


def test_frankie_files_one_issue_from_another_directory(
    tracker: Path, mock_gh_cli: MockGhCli
) -> None:
    registered = _run(["repo", "add", "--as", "demo", "--no-hooks"], tracker, confirmed=True)
    assert registered.returncode == 0, registered.stderr
    args = ["task", "create", "--repo", "demo", "--json", "--title", "Keep the theme"]
    env = {"GH_REPO": "unrelated/project", "CODEX_CLI": "1"}
    before = mock_gh_cli["state_file"].read_bytes()
    review = _run([*args, "--preview"], tracker.parent, env)
    assert review.returncode == 0, review.stderr
    draft = json.loads(review.stdout)
    assert draft["destination"] == "github.com/test/e2e-project"
    assert mock_gh_cli["state_file"].read_bytes() == before
    apply = [*args, "--apply", draft["id"]]
    created = _run(apply, tracker.parent, env)
    assert created.returncode == 0, created.stderr
    assert json.loads(created.stdout)["url"] == "https://github.com/test/e2e-project/issues/22"
    assert _run(apply, tracker.parent, env).returncode != 0
    writes = [
        args for args in _read_gh_log(mock_gh_cli["log_file"]) if args[:2] == ["issue", "create"]
    ]
    assert len(writes) == 1 and "github.com/test/e2e-project" in writes[0]

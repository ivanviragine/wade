"""Exercise native status rules in real checkouts, with the two trackers simulated."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from tests.integration import test_daily
from tests.integration.test_daily import ORIGIN, REPO, cli, clickup, git, github, pull, result
from wade.config.loader import ConfigError
from wade.config.recipes import parse_settings
from wade.models.continuity import PullRequestKey
from wade.models.run import Pull
from wade.services import project_setup, task_status
from wade.utils.http import HTTPClient

project = test_daily.project

CONFIG = """version: 3
provider:
  name: clickup
  api_token_env: CLIENT_CLICKUP
  settings: {team_id: workspace, list_id: list}
  status_aliases:
    todo: [Backlog, To Do]
    in_progress: [Building, In Progress]
    in_review: [Reviewing, In Review]
  status_rules:
    started: {mode: automatic}
    ready: {mode: automatic, status: Peer review}
    draft: {mode: suggest, status: Revising}
    merged: {mode: automatic, status: Ready for QA}
"""


def prepare(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    config: str = CONFIG,
    confirm: bool = True,
    home: str = "list",
) -> tuple[dict[str, Any], Mock, Mock]:
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "retry")
    (root / ".wade.yml").write_text(config)
    git("add", ".wade.yml")
    git("commit", "-qm", "Configure tasks")
    github(monkeypatch, [])
    request = clickup(monkeypatch, home=home)
    task = request("/api/v2/task/86Ab", timeout=1)
    if confirm:
        monkeypatch.setattr(project_setup, "confirm_action", lambda *_: True)
        assert project_setup.save_setup(project_setup.propose(root), draft_only=False)
    cli("repo", "add", "--as", "client")

    def get(path: str, params: dict[str, str] | None = None, **options: float) -> object:
        if path == "/api/v2/list/list":
            return {
                "id": "list",
                "statuses": [
                    {"status": s, "type": "closed" if s == "Released" else "custom"}
                    for s in ("Building", "Peer review", "Revising", "Ready for QA", "Released")
                ],
            }
        if params and params.get("include_subtasks") == "true":
            assert path == "/api/v2/task/86Ab"
            return task
        return request(path, params=params, **options)

    read = Mock(side_effect=get)
    write = Mock(side_effect=lambda path, *, json: task["status"].update(json))
    monkeypatch.setattr(HTTPClient, "get", read)
    monkeypatch.setattr(HTTPClient, "put", write)
    return task, read, write


def test_personal_start_review_draft_and_qa_handoff(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task, read, write = prepare(project, monkeypatch)
    work = result("start", "PAY-142")
    assert work["status_event"] == "started"
    assert work["status_mode"] == "automatic"
    assert work["task"]["status"] == "Building" and work["suggestion"] is None
    assert "Verified PAY-142" in work["status_result"]
    write.assert_called_once_with("/api/v2/task/86Ab", json={"status": "Building"})
    cli("start", "86Ab")
    opened = pull()
    github(monkeypatch, [opened])
    for command in ("today", "status"):
        ready = result(command)["work"][0]
        assert ready["suggestion"] == "Peer review" and ready["status_event"] == "ready"
        assert "PR #107" in ready["status_reason"]
    assert write.call_count == 1
    assert "different PR" in cli("task", "sync", "86Ab", "--pr", "108", ok=False)
    assert "Verified" in cli("task", "sync", "PAY-142", "--pr", "107")
    assert "No automatic" in cli("task", "sync", "PAY-142")
    github(monkeypatch, [dict(opened, isDraft=True)])
    draft = result("status")["work"][0]
    assert draft["status_event"] == "draft" and draft["status_mode"] == "suggest"
    assert "No automatic" in cli("task", "sync", "86Ab")
    assert "Verified" in cli("task", "update", "86Ab", "--status", "Revising", "--apply")
    assert "No matching" in cli(
        "task", "update", "86Ab", "--status", "Ready for QA", "--apply", ok=False
    )
    merged = dict(opened, state="MERGED", mergedAt=datetime.now(UTC).isoformat())
    github(monkeypatch, [merged])
    head = opened["headRefOid"]
    remote = Pull(
        key=PullRequestKey(repository=REPO, number=107),
        node_id="pr-107",
        url=opened["url"],
        branch="retry",
        head=head,
        base=opened["baseRefName"],
        body="",
        draft=False,
        state="MERGED",
        merged_at=merged["mergedAt"],
        merge_commit=head,
    )
    monkeypatch.setattr(task_status.github, "read", Mock(return_value=remote))
    monkeypatch.setattr(task_status, "remote_target", lambda *args: ("main", remote.base, head))
    assert "No matching" in cli("task", "close", "86Ab", "--apply", ok=False)
    task["subtasks"] = [{"status": {"status": "Open", "type": "open"}}]
    assert "child tasks" in cli("task", "sync", "86Ab", ok=False)
    task["subtasks"] = []
    assert "Verified" in cli("task", "sync", "86Ab", "--pr", "107")
    done = result("today")["work"][0]
    assert not done["task"]["closed"] and not done["suggestion"]
    assert [c.kwargs["json"]["status"] for c in write.call_args_list] == [
        "Building",
        "Peer review",
        "Revising",
        "Ready for QA",
    ]
    assert sum(c.args[0] == "/api/v2/list/list" for c in read.call_args_list) == 4


@pytest.mark.parametrize(
    "mode", ["off", "unapproved", "changed", "other_list", "closed", "unknown"]
)
def test_no_implicit_permission_or_ineligible_writes(
    project: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    config = CONFIG
    if mode == "off":
        config = config.replace("started: {mode: automatic}", "started: {mode: off}")
    if mode in ("closed", "unknown"):
        config = config.replace("Building", "Released" if mode == "closed" else "Not on list")
    _, _, write = prepare(
        project,
        monkeypatch,
        config=config,
        confirm=mode != "unapproved",
        home="elsewhere" if mode == "other_list" else "list",
    )
    if mode == "changed":
        (project / ".wade.yml").write_text(CONFIG + "# unconfirmed edit\n")
    started = result("start", "PAY-142")
    if mode in ("closed", "unknown"):
        assert "Check the optional status" in started["status_result"]
    else:
        assert "No automatic" in cli("task", "sync", "86Ab")
        if mode in ("off", "other_list"):
            assert not started["suggestion"]
        else:
            assert started["status_mode"] == "suggest" and started["suggestion"] == "Building"
    write.assert_not_called()


@pytest.mark.parametrize("answer", ["--snooze", "--dismiss"])
def test_hidden_status_stays_hidden_during_sync(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    _, _, write = prepare(project, monkeypatch)
    cli("link", "86Ab")
    (project / "change.txt").write_text("work")
    assert result("status")["work"][0]["status_mode"] == "automatic"
    cli("task", "update", "86Ab", "--status", "Building", answer)
    assert "No automatic" in cli("task", "sync", "86Ab")
    write.assert_not_called()


@pytest.mark.parametrize(
    "rule", ["typo: {}", "ready: {mode: auto}", "merged: {status: ' '}", "ready: {fake: value}"]
)
def test_invalid_rules_fail_validation(rule: str) -> None:
    with pytest.raises(ConfigError):
        parse_settings(
            (CONFIG.split("  status_rules:")[0] + "  status_rules:\n    " + rule).encode()
        )


def test_direct_correction_needs_an_open_list_status_and_no_delivery(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task, _, write = prepare(project, monkeypatch)
    args = ("task", "move", "--repo", "client", "--apply", "--", "PAY-142")
    assert "Peer review" in task_status.choices(".") and "Released" not in task_status.choices(".")
    assert "verified merge" in cli(*args, "Released", ok=False)
    assert "Cannot verify" in cli(*args, "Not a status", ok=False)
    assert "separate terminal" in cli("task", "move", "PAY-142", "Building", ok=False)
    write.assert_not_called()
    assert "Verified PAY-142" in cli(*args, "Peer review")
    assert "Already Peer review" in cli(*args, "peer review")
    task["status"]["type"] = "closed"
    assert "open task" in cli(*args, "Building", ok=False)
    write.assert_called_once_with("/api/v2/task/86Ab", json={"status": "Peer review"})


def test_direct_correction_can_be_refused_and_rechecks_after_confirmation(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task, _, write = prepare(project, monkeypatch)
    args = ("task", "move", "PAY-142", "Building")
    monkeypatch.setattr(task_status.approval, "confirm_action", lambda *_: False)
    assert "Kept" in cli(*args)

    def another_task(*_: str) -> bool:
        task["id"] = "another"
        return True

    monkeypatch.setattr(task_status.approval, "confirm_action", another_task)
    cli(*args, ok=False)
    write.assert_not_called()


def test_automation_is_canceled_if_the_project_changes_during_a_sync(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, write = prepare(project, monkeypatch)
    cli("link", "PAY-142")
    (project / "change.txt").write_text("working")
    commit = task_status._commit

    def replace_setup(*args: Any, **kwargs: Any) -> object:
        (project / ".wade.yml").write_text(CONFIG.replace("automatic", "suggest"))
        return commit(*args, **kwargs)

    monkeypatch.setattr(task_status, "_commit", replace_setup)
    assert "No automatic" in cli("task", "sync", "PAY-142")
    write.assert_not_called()

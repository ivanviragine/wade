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
from wade.services import project_setup, repo_groups, task_status
from wade.utils.http import HTTPClient

project = test_daily.project

CONFIG = """version: 3
project: {base_branch: feature/payments}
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


@pytest.mark.parametrize("uses_default", [False, True])
def test_personal_start_review_draft_and_qa_handoff(
    project: Path, monkeypatch: pytest.MonkeyPatch, uses_default: bool
) -> None:
    config = (
        CONFIG.replace("project: {base_branch: feature/payments}\n", "") if uses_default else CONFIG
    )
    task, read, write = prepare(project, monkeypatch, config=config)
    assert not (project / ".git/refs/remotes/origin/HEAD").exists()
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
    assert sum(c.args[0] == "/api/v2/list/list" for c in read.call_args_list) == 1
    assert "--pr 107" in cli("task", "sync", "86Ab", ok=False)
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
    github(monkeypatch, [merged], default_branch="feature/payments" if uses_default else "main")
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

    def target(root: Path, requested: str | None) -> tuple[str, str, str]:
        assert root == project and requested == (None if uses_default else "feature/payments")
        return "feature/payments" if uses_default else "main", remote.base, head

    monkeypatch.setattr(task_status, "remote_target", target)
    assert "No matching" in cli("task", "close", "86Ab", "--apply", ok=False)
    task["subtasks"] = [{"status": {"status": "Open", "type": "open"}}]
    assert "child tasks" in cli("task", "sync", "86Ab", "--pr", "107", ok=False)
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


def test_a_status_move_rejects_a_project_selection_changed_during_approval(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, write = prepare(project, monkeypatch)
    cli("project", "create", "Payments", "client")
    reference = "client@" + repo_groups.bound("Payments")

    def remove_from_project(_: str, command: str) -> bool:
        assert reference in command
        cli("project", "remove", "Payments", "client")
        return True

    monkeypatch.setattr(task_status.approval, "confirm_action", remove_from_project)
    result = cli("task", "move", "--repo", reference, "PAY-142", "Building", ok=False)
    assert "repositories of this project have changed" in result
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


def test_disabled_destination_still_describes_the_stage(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = CONFIG.replace("mode: suggest, status: Revising", "mode: off, status: Revising")
    task, _, write = prepare(project, monkeypatch, config=config)
    task["status"]["status"] = "Revising"
    cli("link", "PAY-142")
    github(monkeypatch, [pull()])
    assert result("status")["work"][0]["suggestion"] == "Peer review"
    write.assert_not_called()


@pytest.mark.parametrize(
    "original,bad",
    [("Peer review", "Waiting"), ("Peer review", "Building"), ("Ready for QA", "To Do")],
)
def test_conflicting_rules_are_caught_before_apply(original: str, bad: str) -> None:
    source = CONFIG.replace("    in_progress:", "    blocked: [Waiting]\n    in_progress:")
    with pytest.raises(ConfigError, match="status_rules"):
        parse_settings(source.replace(original, bad).encode())


def test_sync_respects_a_human_reversal_and_equivalent_names(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task, _, write = prepare(project, monkeypatch)
    cli("start", "86Ab")
    task["status"]["status"] = "To Do"
    (project / "change.txt").write_text("more work on the same link")
    assert "No automatic" in cli("task", "sync", "86Ab")
    assert result("today")["work"][0]["status_mode"] == "suggest"
    assert write.call_count == 1
    git("add", "change.txt")
    git("commit", "-qm", "Work ready")
    github(monkeypatch, [pull()])
    task["status"]["status"] = "In Review"
    assert result("today")["work"][0]["suggestion"] is None
    task["status"]["status"] = "Building"
    args = ("task", "sync", "PAY-142", "--pr", "107")
    assert "Verified" in cli(*args)
    task["status"]["status"] = "Building"
    assert "No automatic" in cli(*args)
    assert task["status"]["status"] == "Building" and write.call_count == 2
    git("commit", "--allow-empty", "-qm", "New head")
    github(monkeypatch, [pull()])
    assert "Verified" in cli(*args)
    assert write.call_count == 3


@pytest.mark.parametrize("reason", ["wrong_base", "would_close", "offline"])
def test_unproven_handoff_requires_a_decision(
    project: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    config = CONFIG.replace("Ready for QA", "Released") if reason == "would_close" else CONFIG
    task, _, write = prepare(project, monkeypatch, config=config)
    task["status"]["status"] = "Peer review"
    cli("link", "PAY-142")
    opened = pull(baseRefName="another" if reason == "wrong_base" else "feature/payments")
    github(monkeypatch, [opened])
    result("status")
    github(monkeypatch, [dict(opened, state="MERGED", mergedAt=datetime.now(UTC).isoformat())])
    if reason == "offline":
        monkeypatch.setattr(
            task_status.daily_sources, "list_statuses", Mock(side_effect=TimeoutError)
        )
    work = result("today")["work"][0]
    assert work["status_mode"] == "suggest" and work["status_event"] == "merged"
    assert "No automatic" in cli("task", "sync", "PAY-142", "--pr", "107")
    write.assert_not_called()

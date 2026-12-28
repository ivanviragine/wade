"""Ordinary coding sessions should not need a delivery controller."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.integration import test_daily
from tests.integration.test_daily import (
    ORIGIN,
    REPO,
    cli,
    clickup,
    connect,
    git,
    github,
    pull,
    result,
    runner,
)
from wade.cli.main import app
from wade.models.continuity import PullRequestKey
from wade.models.run import Pull
from wade.services import approval, associations, daily, task_status
from wade.services.observer import observe
from wade.utils.http import HTTPClient

project = test_daily.project


def test_start_here_then_update_from_a_conversation(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = clickup(monkeypatch)
    connect()
    before = git("status", "--porcelain"), git("rev-parse", "HEAD"), git("worktree", "list")
    cli("link", "PAY-142")
    assert not result("status")["work"][0]["suggestion"]
    started = result("start", "PAY-142")
    assert started["task"]["key"]["task_id"] == "86Ab"
    assert started["suggestion"] == "In Progress"
    assert "In Progress" in cli("start", "86Ab")
    assert result("today")["work"][0]["suggestion"] == "In Progress"
    assert before == (
        git("status", "--porcelain"),
        git("rev-parse", "HEAD"),
        git("worktree", "list"),
    )

    task = request("/api/v2/task/86Ab", timeout=1)
    put = Mock(side_effect=lambda path, *, json: task["status"].update(json))
    monkeypatch.setattr(HTTPClient, "put", put)
    monkeypatch.setattr(approval, "under_agent", lambda: True)
    move = ("task", "update", "PAY-142", "--status", "In Progress")
    # An explicit status action is distinct from passing a yes through stdin.
    assert runner.invoke(app, move, input="y\n").exit_code == 1
    cli(*move, "--apply", "--comment", "not authorized", ok=False)
    cli("task", "update", "PAY-142", "--apply", ok=False)
    cli("task", "update", "PAY-142", "--status", "Done", "--apply", ok=False)
    assert not put.called
    assert "Verified PAY-142" in cli(*move, "--apply")
    assert "Already In Progress" in cli(*move, "--apply")
    put.assert_called_once_with("/api/v2/task/86Ab", json={"status": "In Progress"})
    assert not result("status")["work"][0]["suggestion"]


def test_verified_ready_draft_and_completion_from_the_same_tool(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crossby.hooks import parse_event

    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "retry")
    request = clickup(monkeypatch, status="In Progress")
    opened = pull()
    github(monkeypatch, [dict(opened, isDraft=True)])
    connect()
    cli("start", "PAY-142")
    task = request("/api/v2/task/86Ab", timeout=1)

    # Full task reads include children and use the client's default timeout.
    def get(path: str, params: dict[str, str] | None = None, **options: float) -> object:
        if params and params.get("include_subtasks") == "true":
            assert path == "/api/v2/task/86Ab"
            return task
        return request(path, params=params, **options)

    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=get))
    put = Mock(side_effect=lambda path, *, json: task["status"].update(json))
    monkeypatch.setattr(HTTPClient, "put", put)
    monkeypatch.setattr(approval, "under_agent", lambda: True)

    def move(target: str, *, ok: bool = True) -> str:
        return cli(
            "task",
            "update",
            "--repo",
            "client",
            "--status",
            target,
            "--apply",
            "--",
            "PAY-142",
            ok=ok,
        )

    def action(command: str) -> None:
        event = parse_event(
            json.dumps(
                {
                    "hook_event_name": "PostToolUse",
                    "cwd": str(project),
                    "tool_use_id": command,
                    "tool_name": "exec_command",
                    "tool_input": {"cmd": command},
                    "tool_response": {"exit_code": 0},
                }
            )
        )
        assert observe("codex", event) is None
        assert "PR change" in cli("reminders")

    action("gh pr ready 107")
    assert "No matching" in move("In Review", ok=False)
    assert not put.called
    github(monkeypatch, [opened])
    assert "different PR" in cli(
        "task", "update", "PAY-142", "--status", "In Review", "--apply", "--pr", "108", ok=False
    )
    assert not put.called
    assert "Verified" in move("In Review")
    assert "No pending" in cli("reminders")
    action("gh pr ready --undo 107")
    github(monkeypatch, [dict(opened, isDraft=True)])
    assert "Verified" in move("In Progress")
    assert "No pending" in cli("reminders")
    action("gh pr merge --squash 107")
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
    task["subtasks"] = [{"status": {"status": "Open", "type": "open"}}]
    assert "child tasks" in move("Done", ok=False)
    task["subtasks"] = []
    assert "Verified" in move("Done")
    assert "Already" in move("Done")
    assert "No pending" in cli("reminders")
    assert [call.kwargs["json"]["status"] for call in put.call_args_list] == [
        "In Review",
        "In Progress",
        "Done",
    ]


def test_active_task_details_get_time_before_inactive_pr_history(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    request = clickup(monkeypatch)
    github(monkeypatch, [])
    connect()
    cli("activity", "sync", "--repo", "client")
    git("switch", "-qc", "older")
    previous = request("/api/v2/task/86Ab", timeout=1)
    opened = pull()
    pages = github(monkeypatch, [opened])
    cli("start", "PAY-142")
    git("switch", "-q", "-")
    calls: list[str] = []

    def details(path: str, **options: object) -> object:
        if path == "/api/v2/list/list/task":
            return {"tasks": []}
        if path == "/api/v2/task/current":
            calls.append("current")
            return dict(previous, id="current", custom_id=None)
        if path == "/api/v2/task/86Ab":
            calls.append("older")
        return request(path, **options)

    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=details))
    pages.side_effect = lambda *a, **k: calls.append("github") or pages.return_value
    cli("link", "current")
    calls.clear()
    cli("status")
    assert calls == ["current", "github", "older"]

    # A failed historical lookup is also the GitHub observation for this refresh.
    # The caller's overall cap still applies to this early read.
    pages.reset_mock()
    pages.side_effect = TimeoutError()
    view = daily.collect(seconds=4)
    assert pages.call_count == 1
    assert 0 < pages.call_args.kwargs["timeout"] <= 4
    [coverage] = [item for item in view.coverage if item.source == "github"]
    assert coverage.gaps[0] == "refresh timed out"


def test_no_false_dismissal_if_another_session_changed_the_suggestion(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = clickup(monkeypatch)
    connect()
    cli("start", "PAY-142")

    def decline(*_args: object) -> bool:
        request("/api/v2/task/86Ab", timeout=1)["status"]["status"] = "In Progress"
        daily.collect("client")
        return False

    monkeypatch.setattr(approval, "confirm_action", decline)
    output = cli("task", "update", "PAY-142", "--status", "In Progress", ok=False)
    assert "suggestion changed" in output
    assert "dismissed" not in output


def test_relink_to_verify_a_changed_target_and_skip_broken_history(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch, status="In Progress")
    connect()
    opened = pull()
    github(monkeypatch, [opened])
    assert result("start", "PAY-142")["suggestion"] == "In Review"
    [saved] = (Path.home() / ".wade" / "personal" / "links").glob("*/*.json")
    bad = saved.with_name("unreadable.json")
    bad.write_text("{bad")
    view = result("status")
    assert "unreadable local link" in json.dumps(view["coverage"])
    assert view["work"][0]["suggestion"] == "In Review"
    github(monkeypatch, [dict(opened, baseRefName="integration")])
    assert not result("status")["work"][0]["suggestion"]
    assert "No pending" in cli("reminders")
    assert not result("start", "PAY-142")["suggestion"]
    cli("unlink")
    assert result("start", "PAY-142")["suggestion"] == "In Review"
    assert json.loads(saved.read_text())["pr_base"] == "integration"
    assert bad.read_text() == "{bad"


def test_decline_in_chat_and_keep_binary_tasks_open(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = clickup(monkeypatch)
    connect()
    cli("start", "PAY-142")
    args = ("task", "update", "PAY-142", "--status", "In Progress")
    cli(*args, "--apply", "--dismiss", ok=False)
    cli(*args, "--snooze", "--apply", ok=False)
    assert "dismissed" in cli(*args, "--dismiss")
    assert not result("today")["work"][0]["suggestion"]
    assert request("/api/v2/task/86Ab", timeout=1)["status"]["status"] == "To Do"
    cli("unlink")
    assert not any(w["suggestion"] for w in result("status")["work"])
    cli("repo", "remove", "client")
    tasks = project / "issues.md"
    tasks.write_text("# Tasks\n\n## #001 Investigate a retry\n")
    cli("repo", "add", "--as", "desk", "--provider", "markdown", "--tasks-file", "issues.md")
    work = result("start", "001")
    assert work["task"]["key"]["task_id"] == "001"
    assert not work["suggestion"] and "In Progress" not in json.dumps(work)
    assert tasks.read_text().endswith("## #001 Investigate a retry\n")


@pytest.mark.parametrize(
    ("history", "new_commit"),
    [
        ("merged", True),
        ("closed", True),
        ("both", True),
        ("both", False),
        ("pinned", True),
        ("pinned", False),
        ("switched", False),
    ],
)
def test_finished_pr_does_not_own_a_new_task(
    project: Path, monkeypatch: pytest.MonkeyPatch, history: str, new_commit: bool
) -> None:
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "retry")
    clickup(monkeypatch)
    connect()
    yesterday = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    old = pull(createdAt=yesterday)
    parked = history in ("pinned", "switched")
    if parked:
        cli("park")
        github(monkeypatch, [old])
        cli("status")
        assert result("resume", "--offline")["checkpoint"]["links"]["pr"]["number"] == 107
    previous = []
    if parked or history in ("closed", "both"):
        previous.append(
            dict(old, state="CLOSED", closedAt=None if history == "both" else yesterday)
        )
    if history in ("merged", "both"):
        previous.append(pull(106, createdAt=yesterday, state="MERGED", mergedAt=yesterday))
    github(monkeypatch, previous)
    assert result("start", "PAY-142")["suggestion"] == "In Progress"
    if new_commit:
        git("commit", "--allow-empty", "-qm", "fix: retry")
    view = result("status")
    [work] = [row for row in view["work"] if row["task"]]
    assert work["suggestion"] == "In Progress" and not work["pulls"]
    assert {p["key"]["number"] for row in view["work"] for p in row["pulls"]} == {
        p["number"] for p in previous
    }
    # The first refresh on the new PR can come after the merge.
    replacement = pull(108)
    if parked:
        replacement.update(state="MERGED", mergedAt=datetime.now(UTC).isoformat())
    if history == "switched":
        git("switch", "-q", "-")
    # A known historical PR can fall off the recent page.
    github(
        monkeypatch,
        [replacement] if history == "pinned" and new_commit else [*previous, replacement],
    )
    [updated] = [row for row in result("status")["work"] if row["task"]]
    assert updated["suggestion"] == ("Done" if parked else "In Review")
    assert "--pr 108" in updated["command"]
    if parked:
        saved = result("resume", "--pr", "107", "--offline")["checkpoint"]
        assert saved["links"]["pr"]["number"] == 107
        if history == "switched":
            git("switch", "-q", "retry")
        assert result("park")["links"]["pr"]["number"] == 108


@pytest.mark.parametrize("advanced", [False, True])
def test_resume_by_pr_can_find_a_handoff_from_before_the_task_link(
    project: Path, monkeypatch: pytest.MonkeyPatch, advanced: bool
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    cli("park", "--next", "Check retries")
    old = pull(state="MERGED", mergedAt=datetime.now(UTC).isoformat())
    github(monkeypatch, [old])
    cli("link", "PAY-142")
    if advanced:
        git("commit", "--allow-empty", "-qm", "fix: retry")
        github(monkeypatch, [old, pull(108)])
        cli("status")
    saved = result("resume", "--pr", "107")["checkpoint"]
    assert saved["next_action"] == "Check retries"
    assert result("resume", "--pr", "107", "--offline")["checkpoint"] == saved
    if not advanced:
        assert result("start", "PAY-142")["suggestion"] == "In Progress"
        git("commit", "--allow-empty", "-qm", "fix: retry")
    # A requested PR can be outside the normal recent page.
    github(monkeypatch, [pull(108)])
    [current] = [w for w in result("status")["work"] if w["task"]]
    assert current["suggestion"] == "In Review" and "--pr 108" in current["command"]
    assert result("resume", "--pr", "107", "--offline")["checkpoint"] == saved


def test_reusing_a_parked_commit_preserves_its_empty_pr(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "retry")
    clickup(monkeypatch)
    connect()
    github(monkeypatch, [])
    cli("start", "PAY-142")
    cli("park")
    original = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-qm", "fix: retry")
    old = pull()
    github(monkeypatch, [old])
    cli("status")
    git("branch", "-m", "other")
    git("switch", "-qc", "retry", original)
    old.update(state="CLOSED", closedAt=datetime.now(UTC).isoformat())
    github(monkeypatch, [old, pull(108)])
    [current] = [w for w in result("status")["work"] if w["task"]]
    assert "--pr 108" in current["command"]
    assert result("resume", "--offline")["checkpoint"]["links"]["pr"] is None
    assert result("park")["links"]["pr"]["number"] == 108


@pytest.mark.parametrize("timed", [True, False])
def test_closed_during_this_task_is_not_history(
    project: Path, monkeypatch: pytest.MonkeyPatch, timed: bool
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    github(monkeypatch, [])
    opened = pull()
    cli("start", "PAY-142")
    closed_at = datetime.now(UTC).isoformat() if timed else None
    github(monkeypatch, [dict(opened, state="CLOSED", closedAt=closed_at)])
    [work] = [row for row in result("status")["work"] if row["task"]]
    assert work["pulls"][0]["state"] == "closed" and not work["suggestion"]


def test_merge_in_the_link_second_stays_visible(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    github(monkeypatch, [])
    started = result("start", "PAY-142")
    linked = datetime.fromisoformat(started["local"][0]["linked_at"])
    merged = linked.replace(microsecond=0).isoformat()
    github(monkeypatch, [pull(state="MERGED", mergedAt=merged)])
    [work] = [row for row in result("status")["work"] if row["task"]]
    assert work["pulls"][0]["state"] == "merged"
    assert work["suggestion"] != "In Progress"


def test_cached_pr_with_no_close_time_cannot_establish_earlier_work(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    github(monkeypatch, [])
    opened = pull()
    cli("start", "PAY-142")
    git("switch", "-qc", "other")
    request = github(monkeypatch, [dict(opened, state="CLOSED")])
    cli("status")
    git("switch", "-q", "-")
    request.side_effect = TimeoutError("offline")
    [work] = [row for row in result("status")["work"] if row["task"]]
    assert work["pulls"][0]["state"] == "closed" and not work["suggestion"]


def test_cannot_offer_completion_without_saving_the_pr_link(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    github(monkeypatch, [])
    cli("start", "PAY-142")
    github(monkeypatch, [pull(state="MERGED", mergedAt=datetime.now(UTC).isoformat())])
    with monkeypatch.context() as patch:
        patch.setattr(associations, "replace", Mock(side_effect=OSError("unwritable")))
        view = result("status")
        assert not any(row["suggestion"] for row in view["work"])
        assert "could not remember" in json.dumps(view)
    assert result("status")["work"][0]["suggestion"] == "Done"


@pytest.mark.parametrize("handoff", ["none", "before_pr", "with_pr"])
def test_finish_personal_pr_on_its_integration_branch(
    project: Path, monkeypatch: pytest.MonkeyPatch, handoff: str
) -> None:
    git("remote", "add", "origin", ORIGIN)
    tasks = project / "team.md"
    tasks.write_text("# Team\n\n## #001 Fix retry\n\n## #1 One more\n")
    git("add", "team.md")
    git("commit", "-qm", "test: work list")
    # Keep the GitHub identity for the provider fixture, but check the actual
    # advertised destination against a bare Git remote in this sandbox.
    origin = project.parent / "published.git"
    git("init", "--bare", "-q", str(origin))
    git("-C", str(origin), "symbolic-ref", "HEAD", "refs/heads/main")
    git("config", f"url.{origin.as_uri()}.insteadOf", ORIGIN)
    assert git("remote", "get-url", "origin") == origin.as_uri()
    git("push", "-q", str(origin), "HEAD:refs/heads/main", "HEAD:refs/heads/feature/payments")
    git("switch", "-qc", "retry")
    cli("repo", "add", "--as", "client", "--provider", "markdown", "--tasks-file", "team.md")
    github(monkeypatch, [])
    cli("start", "001")
    if handoff == "with_pr":
        github(monkeypatch, [pull()])
        cli("status")
    saved = None
    if handoff != "none":
        saved = result("park", "--next", "Test retries")
        assert result("resume", "001")["checkpoint"] == saved
    (project / "fixed.py").write_text("pass\n")
    git("add", "fixed.py")
    git("commit", "-qm", "fix: retry")
    opened = pull()
    github(monkeypatch, [opened])
    assert not result("status")["work"][0]["suggestion"]
    if saved:
        assert result("resume", "001", "--offline")["checkpoint"] == saved
        if handoff == "before_pr":
            assert "parked commit" in cli("resume", "--pr", "107", ok=False)
    merged = dict(opened, state="MERGED", mergedAt=datetime.now(UTC).isoformat())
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
    lookup = Mock(return_value=remote)
    monkeypatch.setattr(task_status.github, "read", lookup)
    for changed in (dict(merged, id="other"), dict(merged, baseRefName="other")):
        github(monkeypatch, [changed])
        assert not any(w["suggestion"] for w in result("status")["work"])
    github(monkeypatch, [merged])
    assert result("status")["work"][0]["suggestion"] == "closed"
    (project / "later").touch()
    assert not result("status")["work"][0]["suggestion"]
    (project / "later").unlink()
    lookup.return_value = remote.model_copy(update={"node_id": "replacement"})
    args = ("task", "close", "001")
    assert "merged PR changed" in cli(*args, "--apply", ok=False)
    lookup.return_value = remote
    assert "Cannot confirm the merge" in cli(*args, "--apply", ok=False)
    git("push", "-q", str(origin), "HEAD:refs/heads/feature/payments")
    git("switch", "-q", "-")
    git("branch", "-D", "retry")
    assert "feature/payments" in cli(*args, ok=False)
    assert "different PR" in cli(*args, "--apply", "--pr", "108", ok=False)
    assert "Verified" in cli(*args, "--apply", "--pr", "107")
    assert "closed" in tasks.read_text() and "## #1 One more" in tasks.read_text()
    assert "Already" in cli(*args, "--apply")
    assert "closed" in cli("start", "001", ok=False)

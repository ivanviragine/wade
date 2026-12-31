"""Recipes and ordinary work share one cockpit. Status writes are separately authorized."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock

import pytest

from tests.integration import test_delivery
from tests.integration.delivery_project import PR, TASKS, fake_writer, git
from tests.integration.test_activity import fire
from tests.integration.test_daily import listed
from tests.integration.test_delivery import (
    CONFIG,
    SUBMIT,
    URL,
    Host,
    change_base,
    invoke,
)
from wade.models.daily import Daily
from wade.services import approval, daily, daily_views, personal, registration, task_status
from wade.services.delivery import records
from wade.utils.http import APIError, HTTPClient

host = test_delivery.host


def register(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registration, "confirm_action", lambda *_: True)
    monkeypatch.setattr("wade.services.personal_hooks.detected", lambda: ())
    invoke("repo", "add", "--as", "client")


def github_view(
    example: Host, monkeypatch: pytest.MonkeyPatch, issues: list[dict[str, Any]] | None = None
) -> None:
    def read(args: list[str], **kwargs: Any) -> Mock:
        assert "mutation" not in " ".join(args)
        rows = []
        if example.pull:
            rows.append(
                {
                    **example.pull,
                    "createdAt": example.pull.get("createdAt", datetime.now(UTC).isoformat()),
                    "reviewRequests": {"nodes": []},
                    "reviews": {"nodes": []},
                    "viewerDidAuthor": True,
                    "reviewThreads": {"nodes": []},
                    "commits": {"nodes": []},
                    "changes": {"nodes": [{"commit": {"oid": example.pull["headRefOid"]}}]},
                }
            )
        return Mock(
            returncode=0,
            stdout=json.dumps(
                {
                    "data": {
                        "viewer": {"login": "user"},
                        "repository": {
                            "nameWithOwner": "example/test",
                            **listed(rows),
                            "issues": {"nodes": issues or []},
                        },
                    }
                }
            ),
        )

    monkeypatch.setattr("wade.providers.daily.run", read)


def merge(example: Host) -> None:
    saved = example.saved()
    assert saved.head
    git(example.root, "push", "origin", f"{saved.head}:refs/heads/integration")
    example.pull.update(
        state="MERGED", mergedAt=datetime.now(UTC).isoformat(), mergeCommit={"oid": saved.head}
    )


@pytest.mark.parametrize("initial", ["open", "in_progress"])
def test_parked_run_and_ordinary_checkout_then_markdown_merge(
    host: Host, monkeypatch: pytest.MonkeyPatch, initial: str
) -> None:
    if initial == "in_progress":
        change_base(host, "ISSUES.md", TASKS.replace("state: open", "state: in_progress", 1))
    register(monkeypatch)
    github_view(host, monkeypatch)
    (host.root / "restaurant.py").touch()
    fake_writer(host.root, monkeypatch, "echo first > fix.py\n")
    assert "parked" in invoke("implement", "42")
    if initial == "open":
        assert "No matching" in invoke("task", "update", "42", "--status", "in_progress", code=1)
    saved = host.saved()
    with monkeypatch.context() as context:
        context.chdir(saved.checkout)
        assert "active delivery" in (fire("claude", "SessionStart") or "")
    view = daily.collect("client", offline=True)
    [work] = [w for w in view.work if w.task and w.task.key.task_id == "42"]
    [row] = work.local
    assert row.delivery and row.delivery.phase == "parked" and row.delivery.started
    assert row.delivery.run_id == saved.id and row.delivery.base == "integration"
    assert "Resume" in view.attention[0].reason
    with monkeypatch.context() as context:
        context.chdir(saved.checkout)
        invoke("link", "43")
        conflict = daily.collect("client", offline=True)
        [managed] = [w for w in conflict.work if any(r.delivery for r in w.local)]
        assert managed.uncertain and managed.local[0].snapshot and managed.local[0].snapshot.changes
        assert not managed.suggestion and "delivery conflicts" in invoke("status", "--offline")
        invoke("unlink")
    assert (
        "restaurant.py" in view.model_dump_json()
        and "Use precise tests" not in view.model_dump_json()
    )
    fake_writer(host.root, monkeypatch, f"{SUBMIT} > ../first\n")
    assert "published" in invoke("resume", "42")
    assert invoke("today", "--json").count('"url":"' + URL + '/pull/107"') == 1
    assert "last check passed" in invoke("status")
    assert invoke("standup").count("PR #107") == 1
    args = ("task", "update", "42", "--status", "closed")
    assert "No matching" in invoke(*args, code=1)
    merge(host)
    assert "PR #107 merged into integration" in invoke("today")
    assert f"merged into integration · task still {initial}" in invoke("standup")
    host.prompt.reset_mock()
    assert "Verified" in invoke("task", "close", "42")
    assert "Already closed" in invoke(*args)
    host.prompt.assert_called_once()
    assert invoke("standup").count("PR #107") == 1
    assert "task still" not in invoke("standup")
    assert (host.root / "ISSUES.md").read_text().count("state: closed") == 1
    assert not git(host.root, "diff", "--cached", "--stat")


def issue_project(
    example: Host,
    monkeypatch: pytest.MonkeyPatch,
    *,
    parent: bool = False,
    dependency: dict[str, str] | None = None,
    policy: str = "",
) -> tuple[dict[str, Any], list[str]]:
    change_base(example, ".wade.yml", CONFIG.replace("name: markdown", f"name: github{policy}"))
    register(monkeypatch)
    github_view(example, monkeypatch)
    issue: dict[str, Any] = {
        "number": 42,
        "title": "Fix checkout",
        "state": "open",
        "body": "One retry per call",
        "html_url": URL + "/issues/42",
        "labels": [{"name": "complexity:easy"}],
    }
    if dependency is not None:
        issue["body"] += "\n\n**Depends on:** #39"
    if parent:
        issue["sub_issues_summary"] = {"total": 3, "completed": 2}
    writes: list[str] = []

    def respond(args: list[str], **kwargs: Any) -> Mock:
        assert args[:4] == ["gh", "api", "--hostname", "github.com"]
        if dependency is not None and "repos/example/test/issues/39" in args:
            if dependency["state"] == "unknown":
                return Mock(returncode=1, stdout="")
            return Mock(
                returncode=0,
                stdout=json.dumps(
                    {
                        "number": 39,
                        "title": "Prepare checkout",
                        "html_url": URL + "/issues/39",
                        "state": dependency["state"],
                    }
                ),
            )
        assert "repos/example/test/issues/42" in args
        if "PATCH" in args:
            assert "state=closed" in args and "state_reason=completed" in args
            issue["state"] = "closed"
            writes.append("42")
            raise subprocess.TimeoutExpired(args, 20)
        return Mock(returncode=0, stdout=json.dumps(issue))

    monkeypatch.setattr("wade.providers.github.run", respond)
    fake_writer(example.root, monkeypatch, f"echo one > fix.py\n{SUBMIT} > ../first\n")
    assert "published" in invoke("implement", "42")
    assert "Refs #42" in str(example.pull["body"])
    merge(example)
    example.prompt.reset_mock()
    return issue, writes


@pytest.mark.parametrize("mode", ["off", "suggest", "automatic"])
def test_explicit_merge_policy_uses_references_even_on_default_branch(
    host: Host, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    git(host.root.parent / "origin.git", "symbolic-ref", "HEAD", "refs/heads/integration")
    _, writes = issue_project(
        host, monkeypatch, policy=", status_rules: {merged: {mode: " + mode + "}}"
    )
    assert "Closes" not in str(host.pull["body"])
    assert ("task update" in invoke("today")) == (mode != "off")
    assert not writes
    task_status.preapproved(host.saved(), "merged")
    host.prompt.assert_not_called()
    assert writes == (["42"] if mode == "automatic" else [])


def test_standalone_closure_rechecks_body_dependencies_even_on_the_github_page(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    dependency = {"state": "closed"}
    issue, writes = issue_project(host, monkeypatch, dependency=dependency)
    row = {
        "number": 42,
        "title": issue["title"],
        "state": "OPEN",
        "url": issue["html_url"],
        "body": issue["body"],
        "labels": {"nodes": []},
        "assignees": {"nodes": []},
        "blockedBy": {"nodes": []},
    }
    github_view(host, monkeypatch, [row])
    args = ("task", "close", "42")
    for state in ("open", "unknown"):
        dependency["state"] = state
        assert "wade task update 42" not in invoke("today")
        assert "No matching" in invoke(*args, code=1)
    host.prompt.assert_not_called()

    # Even a list page without dependency details cannot overrule a fresh single read.
    row.pop("body")
    dependency["state"] = "closed"

    def reopen(*_: str) -> bool:
        dependency["state"] = "open"
        return True

    host.prompt.side_effect = reopen
    assert "No matching" in invoke(*args, code=1)
    assert issue["state"] == "open" and not writes
    host.prompt.side_effect = None
    dependency["state"] = "closed"
    row["body"] = issue["body"]
    assert "Verified" in invoke(*args) and writes == ["42"]


def test_only_full_verified_integration_delivery_can_close_the_individual_issue(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue, writes = issue_project(host, monkeypatch)
    args = ("task", "update", "42", "--repo", "client", "--status", "closed")
    assert "wade task update 42" in invoke("status")
    with monkeypatch.context() as context:
        context.setattr(approval, "can_confirm", lambda: False)
        assert "published" in invoke("resume", "--pr", "107")
    assert writes == []
    saved = host.saved()
    assert saved.pr == PR
    saved.publication.covers_task = False
    records.save(saved)
    assert "No matching" in invoke(*args, code=1)
    saved.publication.covers_task = True
    records.save(saved)
    host.pull["baseRefName"] = "trunk"
    assert "No matching" in invoke(*args, code=1)
    host.pull["baseRefName"] = "integration"
    host.pull["mergeCommit"] = {"oid": "0" * 40}
    assert "on the agreed branch" in invoke(*args, code=1)
    host.pull["mergeCommit"] = {"oid": saved.head}
    issue["body"] = "Different scope"
    assert "changed requirements" in invoke(*args, code=1)
    issue["body"] = "One retry per call"
    issue["sub_issues_summary"] = {"total": 2, "completed": 1}
    assert "child tasks" in invoke(*args, code=1)
    issue.pop("sub_issues_summary")
    issue["labels"].append({"name": "Blocked"})
    assert "No matching" in invoke(*args, code=1)
    issue["labels"].pop()
    issue["issue_dependencies_summary"] = {"blocked_by": 1, "total_blocked_by": 2}
    assert "No matching" in invoke(*args, code=1)
    issue["issue_dependencies_summary"]["blocked_by"] = 0

    from wade.providers.github import GitHubProvider

    read = GitHubProvider.read_issue
    with monkeypatch.context() as context:

        def unavailable(
            client: GitHubProvider, repo: str, key: str, *, timeout: float = 120
        ) -> Any:
            if timeout == 120:
                raise subprocess.TimeoutExpired(["gh", "PRIVATE"], timeout)
            return read(client, repo, key, timeout=timeout)

        context.setattr(GitHubProvider, "read_issue", unavailable)
        output = invoke(*args, code=1)
        assert "Cannot verify" in output and "PRIVATE" not in output
    host.prompt.assert_not_called()
    monkeypatch.chdir(host.root.parent)
    assert "Verified #42" in invoke(*args)
    assert "Already closed" in invoke(*args)
    assert writes == ["42"] and "integration" in host.prompt.call_args.args[0]
    host.prompt.assert_called_once()
    assert "wade task update" not in invoke("status")


def test_next_day_reads_closed_issue_missing_from_open_page(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue, writes = issue_project(host, monkeypatch)
    issue["state"] = "closed"
    tomorrow = datetime.now().astimezone().date() + timedelta(days=1)
    for offline in (False, True):
        view = daily.collect("client", offline=offline, day=tomorrow)
        (index,) = [i for i, w in enumerate(view.work) if any(p.key == PR for p in w.pulls)]
        item = view.work[index]
        assert item.task and item.task.closed and any(r.delivery for r in item.local)
        assert index in daily_views.ended_earlier(view)
    assert not writes


def test_git_auto_closure_or_late_retarget_keeps_status_read_only(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue, writes = issue_project(host, monkeypatch)
    args = ("task", "update", "42", "--repo", "client", "--status", "closed")
    issue["state"] = "closed"
    assert "Already closed" in invoke(*args)
    host.prompt.assert_not_called()

    def change(*_: str) -> bool:
        host.pull["baseRefName"] = "trunk"
        return True

    issue["state"] = "open"
    host.prompt.side_effect = change
    assert "No matching" in invoke(*args, code=1)
    assert writes == []


@pytest.mark.parametrize(
    "mode",
    [
        "ready",
        "merge",
        "failure",
        "blocked",
        "standard",
        "waiting",
        "ambiguous",
        "off_page",
        "automatic",
        "deselect",
        "same_status",
    ],
)
def test_edit_includes_only_selected_run_actions_and_never_delays_a_pr(
    host: Host, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    config = CONFIG.replace(
        "provider: {name: markdown}",
        """provider:
  name: clickup
  settings: {team_id: workspace, list_id: payments}
  status_aliases: {in_review: [QA, In Review]}""",
    )
    if mode == "ambiguous":
        config = config.replace("[QA, In Review]", "[QA, In Review], blocked: [QA]")
    if mode in ("automatic", "deselect", "same_status"):
        config = config.replace(
            "  status_aliases:",
            """  status_rules:
    started: {mode: automatic}
    ready: {mode: automatic, status: Peer review}
    draft: {mode: automatic}
    merged: {mode: automatic, status: Ready for QA}
  status_aliases:""",
        )
    handoff = "Peer review" if mode == "same_status" else "Ready for QA"
    config = config.replace("Ready for QA", handoff)
    change_base(host, ".wade.yml", config)
    register(monkeypatch)
    github_view(host, monkeypatch)
    monkeypatch.setenv("CLICKUP_API_TOKEN", "PRIVATE TOKEN")
    issue: dict[str, Any] = {
        "id": "42",
        "custom_id": "PAY-142",
        "name": "Fix checkout",
        "team_id": "workspace",
        "status": {"status": "Blocked" if mode == "blocked" else "In Progress", "type": "open"},
        "list": {"id": "payments"},
        "tags": [{"name": "complexity:easy"}],
    }
    writes = []
    if mode in ("automatic", "deselect", "same_status"):
        issue["status"]["status"] = "To Do"
    if mode in ("ready", "waiting"):
        issue["dependencies"] = [{"task_id": "42", "depends_on": "prereq"}]

    def get(path: str, **kwargs: Any) -> dict[str, Any]:
        if path == "/api/v2/task/prereq":
            status = "closed" if mode == "ready" else "open"
            return {
                **issue,
                "id": "prereq",
                "custom_id": None,
                "status": {"status": status, "type": status},
                "dependencies": [],
            }
        if path == "/api/v2/user":
            return {"user": {"id": 1}}
        if path == "/api/v2/list/payments/task":
            on_page = mode != "off_page" and issue["list"]["id"] == "payments"
            return {"tasks": [issue] if on_page else []}
        if path == "/api/v2/list/payments":
            return {
                "id": "payments",
                "statuses": [
                    {"status": name, "type": "custom"}
                    for name in ("In Progress", "Peer review", "Ready for QA")
                ],
            }
        if path == "/api/v2/task/PAY-142":
            if (kwargs["params"] or {}).get("custom_task_ids") != "true":
                raise APIError(404, "Unknown native task")
            assert kwargs["params"]["team_id"] == "workspace"
            return issue
        assert path == "/api/v2/task/42"
        if (kwargs.get("params") or {}).get("include_markdown_description"):
            assert kwargs["params"]["include_subtasks"] == "true"
        return issue

    def put(path: str, json: dict[str, str]) -> None:
        assert path == "/api/v2/task/42"
        writes.append(json["status"])
        if mode == "failure":
            raise TimeoutError
        issue["status"]["status"] = json["status"]

    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=get))
    monkeypatch.setattr(HTTPClient, "put", Mock(side_effect=put))
    monkeypatch.setattr("wade.ui.prompts.is_tty", lambda: True)
    monkeypatch.setattr("wade.ui.prompts.select", lambda *_: 0)
    monkeypatch.setattr("wade.ui.prompts.multi_select", lambda *_: [1 if mode == "merge" else 0])
    if mode == "deselect":

        def decline(_title: str, names: list[str], checked: tuple[int, ...]) -> list[int]:
            assert len(names) == 4 and set(checked) == {0, 1, 2, 3}
            return []

        monkeypatch.setattr("wade.ui.prompts.multi_select", decline)
    fake_writer(host.root, monkeypatch, f"echo one > fix.py\n{SUBMIT} > ../first\n")
    options = () if mode in ("standard", "off_page", "automatic", "same_status") else ("--edit",)
    output = invoke("implement", "PAY-142", *options)
    assert "published" in output and "PRIVATE TOKEN" not in output
    host.prompt.assert_called_once()
    question = host.prompt.call_args.args[0]
    saved = host.saved()
    assert saved.phase == "published" and saved.pr == PR
    assert saved.preview.key.task_id == "42" and saved.preview.custom_id == "PAY-142"
    if mode == "standard":
        assert json.loads(invoke("resume", "PAY-142", "--json"))["id"] == saved.id
    if mode in ("automatic", "same_status"):
        assert {a.when for a in saved.status_actions} == {"ready", "merged", "started", "draft"}
        assert "when the approved checkout is prepared" in question
        assert "Peer review" in question and handoff in question
        assert writes == ["In Progress", "Peer review"]
        # Only unused moves on the same ClickUp task are eligible for another launch.
        preview = saved.preview
        assert {a.when for a in task_status.follow_up(saved, preview)} == {"draft", "merged"}
        for field in ("custom_id", "list_id"):
            assert not task_status.follow_up(saved, preview.model_copy(update={field: "other"}))
        changed = preview.model_copy(deep=True)
        changed.target.config.provider.settings["list_id"] = "elsewhere"
        assert not task_status.follow_up(saved, changed)
        # The operator marked the published PR a draft in the browser.
        host.pull["isDraft"] = True
        assert "Verified" in invoke("task", "sync", "PAY-142", "--pr", str(PR.number))
        assert writes == ["In Progress", "Peer review", "In Progress"]
        host.pull["isDraft"] = False
        # The launch choice for ready was already spent, so offer rather than repeating it.
        assert "No automatic" in invoke("task", "sync", "PAY-142", "--pr", str(PR.number))
        if mode == "automatic":
            fake_writer(host.root, monkeypatch, f"echo two > fix.py\n{SUBMIT} > ../more\n")
            invoke("resume", "--pr", str(PR.number), "--work", "Cover another case")
            saved = host.saved()
            assert [a.when for a in saved.status_actions] == ["merged"]
            assert handoff in host.prompt.call_args.args[0]
            assert writes == ["In Progress", "Peer review", "In Progress"]
        merge(host)
        assert "Verified" in task_status.preapproved(saved, "merged")
        assert writes == ["In Progress", "Peer review", "In Progress", handoff]
        assert "Verified" not in invoke("task", "sync", "PAY-142")
    elif mode == "deselect":
        assert not saved.status_actions and not writes
        assert "Peer review" not in question
        assert "No automatic" in invoke("task", "sync", "PAY-142", "--pr", str(PR.number))
    elif mode == "standard":
        assert not saved.status_actions and writes == []
        assert "QA" in invoke("today") and writes == []
    elif mode == "off_page":
        merge(host)
        remove_old_checkout(host)
        assert "wade task update PAY-142" in invoke("today")
        assert "Verified" in invoke("task", "close", "PAY-142")
        assert writes == ["Done"]
        # Once both pages move on, the archived delivery should disappear quietly.
        host.pull.clear()
        (host.root / ".wade.yml").write_text(config + "exclude: {lists: [private]}\n")
        quiet = invoke("status", "--json")
        assert "eligibility is unverified" not in quiet and saved.id not in quiet
    elif mode == "ambiguous":
        assert "Ambiguous status" in output and "to 'QA'" not in question
        assert [a.when for a in saved.status_actions] == ["merged"] and not writes
    elif mode == "merge":
        assert "after full merge into integration" in question
        assert not task_status.follow_up(saved, saved.preview)  # Only selected for this run.
        assert writes == []
        merge(host)
        assert "Done" in invoke("status") and writes == []
        issue["subtasks"] = [{"status": {"type": "open"}}]
        assert "optional status change" in task_status.preapproved(saved, "merged")
        assert not writes
        issue["subtasks"] = [{"status": {"type": "closed"}}]
        assert "Verified" in task_status.preapproved(saved, "merged")
        task_status.preapproved(saved, "merged")
        issue["status"]["status"] = "In Progress"
        task_status.preapproved(saved, "merged")
        assert writes == ["Done"]
    elif mode in ("blocked", "waiting"):
        assert not writes
    else:
        assert "to 'QA' when the PR is ready" in question
        assert writes == ["QA"]
        if mode == "failure":
            assert "optional status change" in output
        else:
            assert "Verified" in output
    assert personal.by_alias("client").root == host.root
    if mode == "standard":
        (host.root / ".wade.yml").write_text(config + "exclude: {lists: [private]}\n")
        issue["list"]["id"] = "private"
        assert saved.id not in invoke("status", "--json")
        with monkeypatch.context() as context:
            context.chdir(saved.checkout)
            assert not fire("claude", "SessionStart")
            assert not fire(
                "claude", "PostToolUse", tool_name="Edit", tool_input={"file_path": "private-file"}
            )
        issue["list"]["id"] = "other-allowed"
        with monkeypatch.context() as context:
            context.setattr(HTTPClient, "get", Mock(side_effect=TimeoutError))
            assert saved.id not in invoke("status", "--json")
        assert saved.id not in invoke("status", "--offline", "--json")
        active = invoke("status", "--json")
        assert saved.id in active and "private-file" not in active and "QA" in active
        assert saved.id in invoke("status", "--offline", "--json")
        issue["list"]["id"] = "private"
        assert saved.id not in invoke("status", "--json")
        issue["list"]["id"] = "payments"
        assert saved.id in invoke("status", "--json")
        merge(host)
        issue["list"]["id"] = "private"
        assert saved.id not in invoke("status", "--json")
        issue["list"]["id"] = "other-allowed"
        assert "Verified" in invoke("task", "close", "PAY-142")
        assert writes == ["Done"]
        # A missing list does not establish permission to observe this branch.
        saved.preview = saved.preview.model_copy(update={"list_id": None})
        records.save(saved)
        with monkeypatch.context() as context:
            context.chdir(saved.checkout)
            assert not fire("claude", "SessionStart")
            output = invoke("status", "--offline", "--json")
            assert saved.id not in output and saved.branch not in output


def remove_old_checkout(host: Host) -> None:
    from wade.utils import safe_state

    saved = host.saved()
    git(host.root, "worktree", "remove", str(saved.checkout))
    saved.updated = saved.created - timedelta(days=1)
    assert safe_state.atomic_write_state_file(
        saved.common,
        ("delivery", "runs"),
        saved.id + ".json",
        saved.model_dump_json().encode(),
    )


def test_replacement_pr_merge_does_not_suggest_closing_the_original_task(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, writes = issue_project(host, monkeypatch)
    assert "task update 42" in invoke("today")
    view = Daily.model_validate_json(invoke("status", "--json"))
    [work] = [item for item in view.work if item.task and item.task.key.task_id == "42"]
    [saved] = [row.delivery for row in work.local if row.delivery]
    assert saved.matches_pr(work.pulls[0])
    host.pull["id"] = "replacement"
    assert "task update 42" not in invoke("today")
    assert "No matching" in invoke("task", "close", "42", code=1)
    host.prompt.assert_not_called()
    assert not writes


def test_standup_does_not_credit_a_delivery_to_another_pr_linking_the_same_issue(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue_project(host, monkeypatch)
    host.pull.update(
        state="OPEN",
        mergedAt=None,
        mergeCommit=None,
        createdAt=(datetime.now(UTC) - timedelta(days=2)).isoformat(),
        closingIssuesReferences={
            "nodes": [{"number": 42, "repository": {"nameWithOwner": "example/test"}}],
            "pageInfo": {"hasNextPage": False},
        },
    )
    assert "Updated PR #107" in invoke("standup")
    host.pull["id"] = "replacement"
    assert "Updated PR #107" not in invoke("standup")


def test_browser_merge_after_checkout_was_removed_still_offers_task_closure(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, writes = issue_project(host, monkeypatch)
    remove_old_checkout(host)
    assert "task update 42" in invoke("today")
    assert "PR #107 merged into integration" in invoke("standup")
    assert "Verified #42" in invoke("task", "close", "42")
    assert writes == ["42"]


def test_parent_does_not_get_auto_closed_when_the_target_is_default(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(host.root.parent / "origin.git", "symbolic-ref", "HEAD", "refs/heads/integration")
    _, writes = issue_project(host, monkeypatch, parent=True)
    run = host.saved()
    assert run.preview.target.default_branch == "integration"
    assert run.preview.task.has_open_children and not run.publication.covers_task
    assert "Closes" not in str(host.pull["body"])
    assert "task update" not in invoke("today")
    assert not writes

"""Exercise the personal CLI in real checkouts with deterministic provider responses."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from wade.cli.main import app
from wade.services import daily, daily_sources, registration
from wade.utils.http import APIError, HTTPClient

runner = CliRunner()
REPO = "github.com/acme/client"
ORIGIN = f"https://{REPO}"


@pytest.fixture
def project(tmp_git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "temporary home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_git_repo)
    monkeypatch.setattr(registration, "confirm_action", lambda *_: True)
    monkeypatch.setattr("wade.services.personal_hooks.detected", lambda: ())
    return tmp_git_repo


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def cli(*args: str, ok: bool = True) -> str:
    result = runner.invoke(app, list(args))
    assert (result.exit_code == 0) == ok, (result.output, result.exception)
    return result.stdout if ok else result.output


def result(*args: str) -> dict[str, Any]:
    return json.loads(cli(*args, "--json"))


def files() -> str:
    return "\n".join(p.read_text() for p in (Path.home() / ".wade").rglob("*.json"))


def pull(number: int = 107, **overrides: object) -> dict[str, Any]:
    head = git("rev-parse", "HEAD")
    return {
        "number": number,
        "url": f"{ORIGIN}/pull/{number}",
        "state": "OPEN",
        "isDraft": False,
        "viewerDidAuthor": True,
        "headRepository": {"nameWithOwner": "Acme/Client"},
        "headRefName": git("branch", "--show-current"),
        "headRefOid": head,
        "baseRefName": "feature/payments",
        "createdAt": datetime.now(UTC).isoformat(),
        "mergedAt": None,
        "reviewDecision": None,
        "closingIssuesReferences": {"nodes": []},
        "reviewRequests": {"nodes": []},
        "reviewThreads": {"nodes": [{"isResolved": True, "isOutdated": False}]},
        "reviews": {"nodes": []},
        "changes": {"nodes": [{"commit": {"oid": head}}]},
        "commits": {
            "nodes": [{"commit": {"oid": head, "statusCheckRollup": {"state": "SUCCESS"}}}]
        },
        **overrides,
    }


def github(
    monkeypatch: pytest.MonkeyPatch,
    prs: list[dict[str, Any]],
    issues: list[dict[str, Any]] | None = None,
) -> Mock:
    repo = {
        "nameWithOwner": "acme/client",
        "pullRequests": {"nodes": prs},
        "issues": {"nodes": issues or []},
    }
    data = {"data": {"viewer": {"login": "dev"}, "repository": repo}}
    request = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(data)))
    monkeypatch.setattr("wade.providers.daily.run", request)
    return request


def review(number: int, *, submitted: datetime, mine: bool, bot: bool = False) -> dict[str, Any]:
    return {
        "state": "COMMENTED",
        "submittedAt": submitted.isoformat(),
        "viewerDidAuthor": mine,
        "author": {"__typename": "Bot" if bot else "User"},
        "url": f"{ORIGIN}/pull/{number}#review",
        "body": "PRIVATE REVIEW",
    }


def clickup(monkeypatch: pytest.MonkeyPatch, *, status: str = "To Do", home: str = "list") -> Mock:
    monkeypatch.setenv("CLIENT_CLICKUP", "PRIVATE TOKEN")
    task = {
        "id": "86Ab",
        "custom_id": "PAY-142",
        "team_id": "workspace",
        "list": {"id": home},
        "name": "Retry checkout",
        "description": "PRIVATE TASK",
        "status": {"status": status, "type": "open"},
        "url": "https://app.clickup.com/t/86Ab",
        "assignees": [{"id": 1}],
    }

    def get(path: str, params: dict[str, str] | None = None, *, timeout: float) -> dict[str, Any]:
        assert 0 < timeout <= 10
        if path == "/api/v2/user":
            return {"user": {"id": 1}}
        if path == "/api/v2/list/list/task":
            return {"tasks": [task]}
        if path == "/api/v2/task/PAY-142" and not params:
            raise APIError(404, "PRIVATE TOKEN")
        if path == "/api/v2/task/PAY-142":
            assert params == {"custom_task_ids": "true", "team_id": "workspace"}
        return task

    request = Mock(side_effect=get)
    monkeypatch.setattr(HTTPClient, "get", request)
    for method in ("post", "put", "delete"):
        monkeypatch.setattr(
            HTTPClient, method, lambda *_a, **_k: pytest.fail("Unexpected tracker write")
        )
    return request


def connect(*extra: str) -> None:
    cli(
        "repo",
        "add",
        "--as",
        "client",
        "--provider",
        "clickup",
        "--team-id",
        "workspace",
        "--list-id",
        "list",
        "--token-env",
        "CLIENT_CLICKUP",
        *extra,
    )


def test_manual_work_from_park_to_browser_pr_task_and_standup(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "feature/checkout")
    clickup(monkeypatch, status="In Progress")
    connect()
    assert not (project / ".wade.yml").exists()
    (project / "code.py").write_text("PRIVATE TEXT")
    before = git("status", "--porcelain"), git("rev-parse", "HEAD")
    assert result("park", "--next", "Test with two workers")["links"]["pr"] is None
    cli("resume", "--pr", "107", ok=False)
    request = github(monkeypatch, [pull()])
    first = result("status")
    assert first["work"][0]["local"][0]["checkpoint"]["links"]["pr"]["number"] == 107
    assert request.call_count == 1
    args = request.call_args.args[0]
    assert args[:4] == ["gh", "api", "graphql", "--hostname"]
    assert "mutation" not in args[6]
    taskless = result("resume", "--pr", "107")["checkpoint"]
    assert taskless["links"]["task"] is None
    linked = result("link", "PAY-142")
    assert linked["task"]["key"] == {"provider": "clickup", "scope": "workspace", "task_id": "86Ab"}
    for selector in [("PAY-142",), ("86Ab",), ("--pr", "107")]:
        saved = result("resume", *selector)["checkpoint"]
        assert saved["links"]["task"]["task_id"] == "86Ab"
        assert saved["next_action"] == "Test with two workers"
    status = result("status", "--repo", "client")
    [group] = status["work"]
    assert group["suggestion"] == "In Review"
    assert group["pulls"][0]["base"] == "feature/payments"
    assert group["pulls"][0]["checks"] == "SUCCESS"
    assert group["pulls"][0]["open_threads"] == 0
    attention = result("today")["attention"]
    assert result("next")["action"] == attention[0]
    assert "In Review" in attention[0]["reason"]
    report = result("standup", "--plan", "Reproduce with two workers")
    assert report["plans"] == ["Reproduce with two workers"]
    [line] = report["observed"]
    assert "PAY-142" in line["text"] and "working diff" in line["text"]
    assert f"{ORIGIN}/pull/107" in line["evidence"]
    for format_name in ("markdown", "plain", "slack", "json"):
        assert "PAY-142" in cli("standup", "--format", format_name)
    assert "Test with two workers" not in cli("standup")
    assert before == (git("status", "--porcelain"), git("rev-parse", "HEAD"))
    assert not any(s in files() for s in ["PRIVATE TOKEN", "PRIVATE TEXT", "PRIVATE TASK"])
    cli("unlink")
    cli("resume", "PAY-142", ok=False)
    assert result("resume", "--pr", "107")["checkpoint"]["links"]["task"] is None
    assert before == (git("status", "--porcelain"), git("rev-parse", "HEAD"))


def test_markdown_links_are_local_exact_and_require_confirmation_to_replace(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "local")
    assert "--provider" in cli("link", "001", ok=False)
    tasks = project / "team.md"
    tasks.write_text("# Team\n\n## #001 Fix retry\n\nPRIVATE BODY\n\n## #1 One more\n")
    original = tasks.read_bytes()
    cli("repo", "add", "--provider", "markdown", "--tasks-file", "team.md")
    cli("link", "001")
    cli("park")
    assert result("resume", "001")["checkpoint"]["links"]["task"]["task_id"] == "001"
    cli("resume", "1", ok=False)
    assert "separate terminal" in cli("link", "1", ok=False)
    assert "Fix retry" in cli("status")
    monkeypatch.setattr(daily_sources, "confirm_action", lambda *_: True)
    cli("link", "1")
    cli("resume", "001", ok=False)
    assert result("resume", "1")["checkpoint"]["links"]["task"]["task_id"] == "1"
    git("switch", "-qc", "other")
    assert result("park")["links"]["task"] is None
    cli("unlink")
    git("switch", "-q", "-")
    assert result("resume", "1")["checkpoint"]["links"]["task"]["task_id"] == "1"
    assert tasks.read_bytes() == original and "PRIVATE BODY" not in files()


@pytest.mark.parametrize("case", ["wrong-head", "fork", "ambiguous", "branch-only"])
def test_uncertain_browser_activity_does_not_retarget_a_checkpoint(
    project: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    cli("park")
    prs = {
        "wrong-head": [pull(headRefOid="b" * 40)],
        "fork": [pull(headRepository={"nameWithOwner": "fork/client"})],
        "ambiguous": [pull(), pull(108)],
        "branch-only": [pull(headRefName="other")],
    }[case]
    github(monkeypatch, prs)
    status = result("status")
    if case == "ambiguous":
        assert any(w["uncertain"] for w in status["work"])
    cli("resume", "--pr", "107", ok=False)
    assert result("resume")["checkpoint"]["links"]["pr"] is None


def test_offline_and_failed_reads_keep_the_source_timestamp_and_local_changes(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    request = github(monkeypatch, [pull()])
    initial = result("status")
    (project / "changed").touch()
    cached = result("status", "--offline")
    assert request.call_count == 1
    assert cached["coverage"][-1]["state"] == "cached"
    assert initial["coverage"][-1]["at"] == cached["coverage"][-1]["at"]
    assert "changed" in json.dumps(cached["work"])
    request.side_effect = TimeoutError("PRIVATE ERROR")
    assert "timed out" in cli("today")
    assert "PRIVATE ERROR" not in cli("today")
    git("remote", "set-url", "origin", "https://github.com/other/client")
    assert "unavailable" in cli("status", "--offline")
    assert "acme/client" not in cli("status", "--offline", "--json")
    monkeypatch.setattr("wade.providers.daily.run", lambda *_a, **_k: pytest.fail("Over deadline"))
    view = daily.collect(seconds=0)
    assert "timed out" in view.coverage[-1].gaps[0]
    assert view.work[0].local[0].snapshot.changes


def test_submitted_reviews_use_local_dates_and_never_credit_bots_or_replies(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    now = datetime.now().astimezone()
    yesterday = now - timedelta(days=1)
    prs = [
        pull(
            reviews={
                "nodes": [
                    review(107, submitted=now, mine=False, bot=True),
                    review(107, submitted=now, mine=False),
                ]
            },
            state="MERGED",
            mergedAt=now.isoformat(),
        ),
        pull(
            108,
            headRefName="peer",
            viewerDidAuthor=False,
            reviews={"nodes": [review(108, submitted=yesterday, mine=True)]},
        ),
        pull(
            109,
            headRefName="peer-2",
            viewerDidAuthor=False,
            reviews={
                "nodes": [
                    {
                        **review(109, submitted=now, mine=True),
                        "comments": {"nodes": [{"replyTo": {"id": "reply"}}]},
                    }
                ]
            },
        ),
    ]
    github(monkeypatch, prs)
    today = cli("standup")
    assert "merged into feature/payments" in today and "Automated review" in today
    assert "Incoming review" in today and "Reviewed" not in today
    past = cli("standup", "--date", yesterday.date().isoformat())
    assert "Reviewed client #108" in past and "#107" not in past and "#109" not in past
    assert "PRIVATE REVIEW" not in files()


def test_standup_attributes_reachable_history_to_the_pr_containing_each_commit(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    first = git("rev-parse", "HEAD")
    prior = pull(
        106, headRefName="previous", state="MERGED", mergedAt=datetime.now(UTC).isoformat()
    )
    (project / "change").touch()
    git("add", "change")
    git("commit", "-qm", "fix: follow up")
    second = git("rev-parse", "HEAD")
    github(monkeypatch, [pull(), prior])
    entries = result("standup")["observed"]
    assert len(entries) == 2
    for number, commit in [(106, first), (107, second)]:
        [line] = [r for r in entries if f"PR #{number}" in r["text"]]
        assert "1 commit" in line["text"]
        assert f"{ORIGIN}/commit/{commit}" in line["evidence"]


def test_exclusions_and_workspace_checks_precede_storage(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = clickup(monkeypatch)
    connect("--exclude-task", "PAY-142")
    cli("link", "PAY-142", ok=False)
    assert request.call_count == 0
    cli("link", "86Ab", ok=False)
    cli("link", "wrong-id", ok=False)
    assert "Retry checkout" not in cli("status", "--json")
    assert "Retry checkout" not in files()
    cli("repo", "add", "--as", "client", "--exclude-list", "list")
    request.reset_mock()
    assert "list excluded" in cli("status")
    assert request.call_count == 0
    cli("repo", "add", "--provider", "clickup", "--team-id", "foreign", "--list-id", "other")
    monkeypatch.setenv("CLICKUP_API_TOKEN", "OTHER")
    cli("link", "86Ab", ok=False)
    assert "Retry checkout" not in files()


def test_new_filters_hide_linked_evidence_in_all_views(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clickup(monkeypatch)
    connect()
    (project / "local.txt").touch()
    cli("link", "PAY-142")
    cli("park", "--next", "keep private")
    cli("repo", "add", "--exclude-task", "86Ab")
    for args in [("today",), ("status",), ("standup",), ("next",), ("activity", "sync")]:
        output = cli(*args, "--json")
        assert not any(text in output for text in ["keep private", "local.txt", "Retry checkout"])
    cli("resume", "PAY-142", ok=False)
    cli("unlink")
    assert "local.txt" in cli("status", "--json")


def test_changed_clickup_list_withholds_previous_branch_and_browser_pr(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect("--exclude-list", "hidden")
    (project / "sensitive.py").touch()
    cli("link", "86Ab")
    cli("park", "--next", "sensitive note")
    github(monkeypatch, [pull()])
    assert "sensitive.py" in cli("status", "--json")
    clickup(monkeypatch, home="hidden")
    for args in [("status",), ("today", "--offline"), ("standup",)]:
        output = cli(*args, "--json")
        assert "withheld" in output
        assert not any(s in output for s in ["sensitive", "Retry checkout", "/pull/107", "PAY-142"])
    cli("resume", "--pr", "107", ok=False)
    cli("park", ok=False)
    assert "sensitive" not in cli("activity", "sync", "--json")
    cli("unlink")
    assert "sensitive.py" in cli("status", "--json")


def test_project_status_names_blocks_and_suggestions_require_actual_work(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(
        "version: 3\nprovider:\n  name: clickup\n  api_token_env: CLIENT_CLICKUP\n"
        "  settings: {team_id: workspace, list_id: list}\n"
        "  status_aliases: {todo: [Pending], blocked: [On hold], in_progress: [Coding]}\n"
    )
    git("add", ".wade.yml")
    git("commit", "-qm", "chore: configure project")
    cli("repo", "add")
    clickup(monkeypatch, status="Pending")
    cli("link", "86Ab")
    assert result("status")["work"][0]["suggestion"] is None
    (project / "fix.py").touch()
    assert result("status")["work"][0]["suggestion"] == "Coding"
    clickup(monkeypatch, status="On hold")
    assert result("next")["action"] is None
    assert "Blocked" in cli("today")


def test_matching_github_issue_and_browser_pr_are_one_choice_ahead_of_blocked_work(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    raw = {"number": 42, "title": "Fix payment", "html_url": f"{ORIGIN}/issues/42"}
    get = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(raw)))
    monkeypatch.setattr("wade.providers.github.run", get)
    cli("link", "42")
    assert get.call_args.args[0][-1] == "repos/acme/client/issues/42"
    cli("park")
    issue = {
        "number": 42,
        "title": "Fix payment",
        "url": raw["html_url"],
        "state": "OPEN",
        "labels": {"nodes": []},
        "assignees": {"nodes": [{"login": "dev"}]},
        "blockedBy": {"nodes": []},
    }
    blocked = {**issue, "number": 43, "title": "Wait", "blockedBy": {"nodes": [{"state": "OPEN"}]}}
    reference = {"number": 42, "repository": {"nameWithOwner": "Acme/Client"}}
    pr = pull(closingIssuesReferences={"nodes": [reference]}, reviewThreads=None)
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "FAILURE"
    peer = pull(
        108,
        headRefName="peer",
        viewerDidAuthor=False,
        reviewRequests={"nodes": [{"requestedReviewer": {"login": "dev"}}]},
    )
    github(monkeypatch, [peer, pr], [issue, blocked])
    today = result("today")
    failed, requested, waiting = today["attention"]
    assert failed["task"]["task_id"] == "42" and failed["pr"]["number"] == 107
    assert "Checks failed" in failed["reason"] and "review" in requested["reason"]
    assert not waiting["actionable"] and result("next")["action"] == failed
    assert "unknown open threads" in cli("status")
    assert result("resume", "--pr", "107")["checkpoint"]["links"]["task"]["task_id"] == "42"


def test_conflicting_github_links_cannot_attach_a_browser_pr(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    raw = {"number": 42, "title": "Fix payment", "html_url": f"{ORIGIN}/issues/42"}
    monkeypatch.setattr(
        "wade.providers.github.run",
        Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(raw))),
    )
    cli("link", "42")
    cli("park")
    reference = {"number": 43, "repository": {"nameWithOwner": "Acme/Client"}}
    github(monkeypatch, [pull(closingIssuesReferences={"nodes": [reference]})])
    assert "ambiguous" in cli("status")
    cli("resume", "--pr", "107", ok=False)

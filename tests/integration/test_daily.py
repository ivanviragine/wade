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
from wade.git.activity import locate
from wade.models.activity import Evidence
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey, WorkLinks
from wade.services import activity, continuity, daily, daily_sources, registration, repo_groups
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
        "id": f"pr-{number}",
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
        "comments": {"nodes": []},
        "reviewThreads": {"nodes": [{"isResolved": True, "isOutdated": False}]},
        "reviews": {"nodes": []},
        "changes": {"nodes": [{"commit": {"oid": head}}]},
        "commits": {
            "nodes": [{"commit": {"oid": head, "statusCheckRollup": {"state": "SUCCESS"}}}]
        },
        **overrides,
    }


def listed(prs: list[dict[str, Any]], *more: str) -> dict[str, Any]:
    """GitHub's open and ended PRs, each a page of its own. `more` names those that go on."""
    return {
        name: {
            "nodes": [pr for pr in prs if (pr.get("state", "OPEN") == "OPEN") == (name == "open")],
            "pageInfo": {"hasNextPage": name in more},
        }
        for name in ("open", "ended")
    }


def github(
    monkeypatch: pytest.MonkeyPatch,
    prs: list[dict[str, Any]],
    issues: list[dict[str, Any]] | None = None,
    *,
    default_branch: str = "main",
    more: tuple[str, ...] = (),
) -> Mock:
    repo: dict[str, Any] = {
        "nameWithOwner": "acme/client",
        "defaultBranchRef": {"name": default_branch},
        **listed(prs, *more),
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
    cli("resume", "--pr", "107", "--offline", ok=False)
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
    assert "ready for review" in line["text"] and "CI failed" not in line["text"]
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


def test_here_uses_the_registered_project_even_in_a_linked_worktree(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    twin, other = project.parent / "topic", project.parent / "unrelated"
    git("worktree", "add", "-qb", "topic", str(twin))
    git("clone", "-q", str(project), str(other))
    cli("repo", "add", "--as", "client")
    monkeypatch.chdir(other)
    assert "register" in cli("status", "--repo", ".", ok=False).lower()
    cli("repo", "add", "--as", "private")
    (other / "secret.txt").touch()
    (twin / "payment.py").touch()
    monkeypatch.chdir(twin)
    for view in ("status", "today", "next", "standup"):
        page = result(view, "--repo", ".", "--offline")
        assert {row["project"] for row in page["coverage"]} == {"client"}
        assert "secret.txt" not in json.dumps(page)
    assert "payment.py" in cli("status", "--repo", ".", "--offline", "--json")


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
    assert "WADE_DECISION" in cli("link", "1", ok=False)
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


def test_a_verified_pr_can_supplement_an_explicit_task_on_repark(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park")
    github(monkeypatch, [pull()])
    cli("status")
    task = TaskKey(provider=ProviderID.GITHUB, scope=REPO, task_id="42")
    saved = continuity.park(project, links=WorkLinks(task=task))
    assert saved.links.pr and saved.links.pr.number == 107
    assert continuity.resume(project, pr=107).checkpoint.links.task == task
    assert continuity.park(project).links == saved.links
    assert continuity.resume(project, task_id="42").checkpoint.links == saved.links


def test_unlinked_personal_task_does_not_reappear_after_reparking(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    cli("park")
    cli("park", "--next", "Continue")
    cli("unlink")
    assert result("park")["links"]["task"] is None
    cli("resume", "PAY-142", ok=False)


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
                        "body": "",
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


def test_slow_first_repository_leaves_time_for_the_second(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "first")
    second = project.parent / "other"
    git("clone", "-q", "--local", str(project), str(second))
    monkeypatch.chdir(second)
    git("remote", "set-url", "origin", ORIGIN)
    cli("repo", "add", "--as", "second")
    request = github(monkeypatch, [pull()])
    request.side_effect = [subprocess.TimeoutExpired(["gh"], 5), request.return_value]
    view = daily.collect(seconds=60)
    timeouts = [call.kwargs["timeout"] for call in request.call_args_list]
    assert 0 < timeouts[0] <= 30 < timeouts[1] <= 60
    assert [s.state for s in view.coverage if s.source == "github"] == ["unavailable", "current"]
    assert any(w.pulls for w in view.work)


def test_submitted_summary_counts_even_with_replies_and_flags_partial_comment_evidence(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    now = datetime.now(UTC)
    partial = {"nodes": [{"replyTo": {"id": "reply"}}], "pageInfo": {"hasNextPage": True}}
    summary = {**review(107, submitted=now, mine=True), "comments": partial}
    unknown = {**review(108, submitted=now, mine=True), "comments": partial, "body": ""}
    inline = {
        **review(109, submitted=now, mine=True),
        "comments": {"nodes": [{"replyTo": None}]},
        "body": "",
    }
    github(
        monkeypatch,
        [
            pull(
                number,
                headRefName=f"peer-{number}",
                viewerDidAuthor=False,
                reviews={"nodes": [item]},
            )
            for number, item in [(107, summary), (108, unknown), (109, inline)]
        ],
    )
    report = cli("standup")
    assert "Reviewed client #107" in report and "Reviewed client #109" in report
    assert "#108" not in report and "partial comments" in report
    assert "PRIVATE REVIEW" not in files()


def test_standup_distinguishes_a_draft_from_review_readiness(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    draft = pull(isDraft=True)
    draft["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "ERROR"
    github(monkeypatch, [draft])
    [entry] = result("standup")["observed"]
    assert "draft · CI failed" in entry["text"]
    assert "ready" not in entry["text"]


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


def test_changing_exclusions_expires_the_old_observation_even_offline(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = clickup(monkeypatch)
    connect()
    assert "Retry checkout" in cli("status")
    assert "Retry checkout" in files()
    cli("repo", "add", "--exclude-task", "PAY-142")
    request.reset_mock()
    assert "Retry checkout" not in cli("status", "--offline")
    assert "Retry checkout" not in files()
    request.assert_not_called()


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


def test_different_tracker_does_not_inherit_titles_or_associate_new_edits(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    cli("park", "--next", "Review with new tracker")
    (project / "team.md").write_text("## #86Ab A different task\n")
    cli("repo", "add", "--provider", "markdown", "--tasks-file", "team.md")
    status = result("status")
    assert "Retry checkout" not in json.dumps(status)
    assert "outside current tracker" in json.dumps(status)
    [work] = [entry for entry in status["work"] if entry["local"]]
    assert work["task"] is None and work["uncertain"]
    cli("resume", "86Ab", ok=False)
    assert "Review with new tracker" in cli("resume")


def test_hidden_links_cover_inactive_branches_and_can_be_cleared_after_a_move(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "topic")
    clickup(monkeypatch)
    connect()
    cli("link", "86Ab")
    hidden = pull(107)
    other = pull(108, headRefName="unrelated")
    github(monkeypatch, [hidden, other])
    git("switch", "-qc", "new-work")
    cli("repo", "add", "--exclude-task", "PAY-142")
    for flags in [(), ("--offline",)]:
        output = cli("status", *flags, "--json")
        assert "/pull/107" not in output and "/pull/108" in output
    git("switch", "-q", "topic")
    assert "/pull/108" in cli("status", "--offline")
    git("switch", "-q", "new-work")
    git("remote", "set-url", "origin", "https://github.com/acme/other")
    query = github(monkeypatch, [hidden, other])
    page = query.return_value.stdout.replace("acme/client", "acme/other").replace(
        "Acme/Client", "Acme/Other"
    )
    query.return_value = subprocess.CompletedProcess([], 0, page)
    moved = cli("status", "--json")
    assert "/pull/107" not in moved and "/pull/108" in moved
    git("switch", "-q", "topic")
    cli("unlink")
    cli("park")
    assert result("resume")["checkpoint"]["links"] == {"task": None, "pr": None}


def test_commit_history_follows_pr_when_switching_without_parking(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    pr = pull()
    cli("activity", "sync")
    git("switch", "-qc", "unrelated")
    github(monkeypatch, [pr])
    [line] = result("standup")["observed"]
    assert "1 commit" in line["text"] and "#107" in line["text"]


def test_inactive_links_check_exclusions_without_replaying_the_tracker_history(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--exclude-task", "99")
    lookup = Mock()
    monkeypatch.setattr("wade.providers.github.run", lookup)
    for number in (42, 43, 44):
        git("switch", "-qc", f"old-{number}")
        raw = {"number": number, "title": "Old work", "html_url": f"{ORIGIN}/issues/{number}"}
        lookup.return_value = subprocess.CompletedProcess([], 0, json.dumps(raw))
        cli("link", str(number))
    git("switch", "-qc", "current-work")
    lookup.reset_mock()
    github(monkeypatch, [pull()])
    assert "/pull/107" in cli("status")
    lookup.assert_not_called()
    assert "/pull/107" in cli("status", "--offline")


def test_resume_external_pr_on_first_try_then_stay_local(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "from-browser")
    cli("repo", "add", "--as", "client")
    (project / "notes").write_text("keep my work")
    before = git("status", "--porcelain")
    cli("park", "--next", "Check the retry")
    # The requested PR is older than the first page of recently updated PRs.
    request = github(monkeypatch, [])
    data = json.loads(request.return_value.stdout)
    data["data"]["repository"]["requested"] = pull(isDraft=True)
    request.return_value.stdout = json.dumps(data)
    reconcile = Mock(wraps=activity.reconcile)
    monkeypatch.setattr(activity, "reconcile", reconcile)
    cli("resume", "--pr", "107", "--offline", ok=False)
    cli("resume", "107", ok=False)
    cli("resume", "--pr", "107", "--branch", "elsewhere", ok=False)
    request.assert_not_called()
    reconcile.assert_not_called()
    monkeypatch.chdir(project.parent)
    found = result("resume", "--repo", "client", "--pr", "107")
    assert found["checkpoint"]["links"]["pr"] == {"repository": REPO, "number": 107}
    assert found["checkpoint"]["next_action"] == "Check the retry"
    assert found["checkpoint"]["links"]["task"] is None
    assert "requested: pullRequest(number:107)" in request.call_args.args[0][6]
    assert request.call_count == 1
    request.reset_mock()
    monkeypatch.chdir(project)
    assert result("resume", "--pr", "107", "--offline") == found
    assert result("resume", "--pr", "107") == found
    request.assert_not_called()
    assert git("status", "--porcelain") == before


def test_resume_miss_does_not_claim_a_different_pr_or_overwrite_a_link(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park")
    for rows in (
        [pull(108)],
        [pull(headRepository={"nameWithOwner": "someone/fork"})],
        [pull(headRefName="unrelated")],
        [pull(), pull(108)],
    ):
        github(monkeypatch, rows)
        error = cli("resume", "--pr", "107", ok=False)
        assert "wade park" not in error
        assert result("resume")["checkpoint"]["links"]["pr"] is None
    request = github(monkeypatch, [pull()])
    request.return_value.returncode = 1
    assert "GitHub" in cli("resume", "--pr", "107", ok=False)
    assert result("resume")["checkpoint"]["links"]["pr"] is None
    request = github(monkeypatch, [pull()])
    cli("resume", "--pr", "107")
    request = github(monkeypatch, [pull(108)])
    cli("resume", "--pr", "108", ok=False)
    request.assert_not_called()
    assert result("resume")["checkpoint"]["links"]["pr"]["number"] == 107


def test_resume_distinguishes_a_missing_pr_from_a_failed_refresh(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park", "--next", "Keep this handoff")
    request = github(monkeypatch, [pull(108)])
    # gh exits 1 with partial data and a NOT_FOUND error on the requested alias.
    data = json.loads(request.return_value.stdout)
    data["data"]["repository"]["requested"] = None
    data["errors"] = [{"type": "NOT_FOUND", "path": ["repository", "requested"]}]
    request.return_value.returncode = 1
    request.return_value.stdout = json.dumps(data)
    assert "PR #107 is unavailable" in cli("resume", "--pr", "107", ok=False)
    data["errors"].append({"type": "FORBIDDEN", "path": ["repository", "issues"]})
    request.return_value.stdout = json.dumps(data)
    assert "Could not verify PR #107" in cli("resume", "--pr", "107", ok=False)
    saved = result("resume", "--offline")["checkpoint"]
    assert saved["next_action"] == "Keep this handoff" and not saved["links"]["pr"]


def test_resume_uses_the_callers_origin_and_can_recover_a_removed_checkout(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sibling = project.parent / "sibling"
    git("config", "extensions.worktreeConfig", "true")
    git("config", "--worktree", "remote.origin.url", ORIGIN)
    git("worktree", "add", "-qb", "topic", str(sibling))
    cli("repo", "add")
    cli("park", "--next", "Primary")
    request = github(monkeypatch, [pull()])
    monkeypatch.chdir(sibling)
    git("config", "--worktree", "remote.origin.url", "https://github.com/other/project")
    cli("resume", "--pr", "107", ok=False)
    request.assert_not_called()
    git("config", "--worktree", "remote.origin.url", ORIGIN)
    cli("park", "--next", "Topic")
    github(monkeypatch, [pull()])
    monkeypatch.chdir(project)
    assert result("resume")["checkpoint"]["links"]["pr"] is None
    git("worktree", "remove", str(sibling))
    recovered = result("resume", "--repo", str(sibling), "--pr", "107")
    assert recovered["current"] is None and recovered["checkpoint"]["next_action"] == "Topic"
    assert "missing" in recovered["notices"][0]


def test_discovery_follows_the_registered_github_host(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = "git.example.org"
    git("remote", "add", "origin", ORIGIN.replace("github.com", host))
    cli("repo", "add")
    cli("park")
    request = github(monkeypatch, [pull(url=f"https://{host}/acme/client/pull/107")])
    cli("resume", "--pr", "107", ok=False)
    request.assert_not_called()
    cli("repo", "add", "--provider", "github")
    recovered = result("resume", "--pr", "107")
    assert recovered["checkpoint"]["links"]["pr"]["repository"] == f"{host}/acme/client"
    assert request.call_args.args[0][4] == host


def test_path_lookup_keeps_an_existing_pr_unambiguous(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    branch = git("branch", "--show-current")
    cli("repo", "add")
    cli("park", "--next", "Original")
    request = github(monkeypatch, [pull()])
    cli("resume", "--pr", "107")
    request.reset_mock()
    git("switch", "-qc", "other")
    sibling = project.parent / "second"
    git("worktree", "add", "-q", str(sibling), branch)
    monkeypatch.chdir(sibling)
    cli("park", "--next", "Separate")
    assert "another checkout" in cli("resume", "--pr", "107", "--repo", str(sibling), ok=False)
    assert result("resume", "--pr", "107")["checkpoint"]["next_action"] == "Original"
    request.assert_not_called()


def test_remote_pr_advance_explains_how_to_refresh_a_park(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park", "--next", "Keep the local change")
    github(monkeypatch, [pull(headRefOid="a" * 40)])
    error = cli("resume", "--pr", "107", ok=False)
    assert "PR #107" in error and "fast-forward" in error and "wade park" in error
    saved = result("resume", "--offline")["checkpoint"]
    assert saved["links"]["pr"] is None and saved["next_action"] == "Keep the local change"


def test_a_new_live_head_cannot_link_an_older_checkpoint(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park", "--next", "Review original work")
    git("commit", "--allow-empty", "-qm", "Reuse the branch")
    github(monkeypatch, [pull()])
    error = cli("resume", "--pr", "107", ok=False)
    assert "parked commit" in error and "wade park" in error and "PR #107" in error
    cli("status")
    old = result("resume")["checkpoint"]
    assert old["links"]["pr"] is None and old["next_action"] == "Review original work"
    cli("park", "--next", "Review new work")
    assert result("resume", "--pr", "107")["checkpoint"]["next_action"] == "Review new work"


def test_resume_does_not_link_work_replaced_during_discovery(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park")
    request = github(monkeypatch, [pull()])

    def replace(*args: object, **kwargs: object) -> object:
        git("commit", "--allow-empty", "-qm", "Different change")
        continuity.park(project, next_action="Later work")
        return request.return_value

    request.side_effect = replace
    cli("resume", "--pr", "107", ok=False)
    saved = result("resume")["checkpoint"]
    assert saved["next_action"] == "Later work" and saved["links"]["pr"] is None


def test_pinned_pr_survives_a_local_commit_without_claiming_matching_heads(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    github(monkeypatch, [pull(reviewDecision="CHANGES_REQUESTED")])
    assert "/pull/107" in cli("status")
    assert result("park")["links"]["pr"]["number"] == 107
    (project / "new.py").touch()
    git("add", "new.py")
    git("commit", "-qm", "fix: local work")
    cli("park")
    view = result("status")
    [group] = [w for w in view["work"] if w["task"]]
    assert group["pulls"][0]["key"]["number"] == 107
    assert group["suggestion"] is None
    assert "differs from" in json.dumps(view)
    assert "Review feedback on PR #107" in view["attention"][0]["reason"]
    assert result("resume", "--pr", "107")["current"]["checkout"]["head"] == git(
        "rev-parse", "HEAD"
    )
    git("switch", "-qc", "different")
    parked = result("status")
    [inactive] = [w for w in parked["work"] if w["task"]]
    assert inactive["uncertain"] and not inactive["suggestion"]


def test_new_pr_after_close_replaces_personal_link_only_on_exact_evidence(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    cli("park")
    github(monkeypatch, [pull()])
    cli("status")
    github(monkeypatch, [pull(state="CLOSED"), pull(108, headRefOid="a" * 40)])
    cli("status")
    assert result("resume")["checkpoint"]["links"]["pr"]["number"] == 107
    github(monkeypatch, [pull(state="CLOSED"), pull(108)])
    cli("status")
    assert result("resume", "--pr", "108")["checkpoint"]["links"]["pr"]["number"] == 108
    cli("resume", "--pr", "107", ok=False)


def test_freshly_branched_commit_does_not_count_for_a_new_task(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clickup(monkeypatch)
    connect()
    git("switch", "-qc", "next-task")
    cli("link", "PAY-142")
    before = result("standup")
    assert all("PAY-142" not in row["text"] for row in before["observed"])
    (project / "change").touch()
    git("add", "change")
    git("commit", "-qm", "fix: new work")
    [linked] = [w for w in result("status")["work"] if w["task"]]
    assert len(linked["commits"]) == 1 and linked["suggestion"] == "In Progress"
    cli("link", "PAY-142")
    [same] = [w for w in result("status")["work"] if w["task"]]
    assert len(same["commits"]) == 1


def test_relink_keeps_earlier_hook_edits_out_of_the_new_task(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = clickup(monkeypatch)
    connect()
    cli("link", "86Ab")
    place = locate(project)
    assert place is not None
    first = Evidence(
        kind="edit", source="claude", at=datetime.now(UTC), location=place, paths=("earlier.py",)
    )
    activity.record(first)
    assert result("status")["work"][0]["suggestion"] == "In Progress"
    get = request.side_effect
    item = get("/api/v2/task/86Ab", timeout=5)
    item.update(id="87Bc", custom_id="PAY-143", name="Second task")
    monkeypatch.setattr(daily_sources, "confirm_action", lambda *_: True)
    cli("link", "87Bc")
    [linked] = [w for w in result("status")["work"] if w["task"]]
    assert linked["suggestion"] is None
    assert "earlier.py" not in json.dumps(linked)
    report = cli("standup")
    assert "PAY-143" not in report and "1 edited path" in report
    activity.record(first.model_copy(update={"at": datetime.now(UTC), "paths": ("later.py",)}))
    cli("link", "PAY-143")
    [current] = [w for w in result("status")["work"] if w["task"]]
    assert current["suggestion"] == "In Progress"
    assert "later.py" in json.dumps(current)
    [new] = [r for r in result("standup")["observed"] if "PAY-143" in r["text"]]
    assert "1 edited path" in new["text"]


def test_link_after_edit_groups_the_live_diff_once(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clickup(monkeypatch)
    connect()
    place = locate(project)
    assert place
    (project / "current.py").touch()
    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)
    for when in (yesterday, now):
        activity.record(
            Evidence(kind="edit", source="codex", at=when, location=place, paths=("current.py",))
        )
    cli("link", "PAY-142")
    report = cli("standup")
    assert "PAY-142" in report and "1 changed path" in report and "(hook)" not in report
    past = cli("standup", "--date", yesterday.astimezone().date().isoformat())
    assert "1 edited path (hook)" in past and "working diff" not in past and "PAY-142" not in past


def test_missing_clickup_credential_keeps_local_work_and_explains_recovery(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLIENT_CLICKUP", raising=False)
    connect()
    (project / "local.txt").touch()
    output = cli("status", "--json")
    assert "local.txt" in output
    assert "CLIENT_CLICKUP" in output and "unavailable" in output
    assert "CLIENT_CLICKUP" in cli("link", "PAY-142", ok=False)


def test_lookup_timeouts_keep_the_page_and_dependency_evidence_is_explicit(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    raw = {
        "number": 42,
        "title": "Payment",
        "html_url": f"{ORIGIN}/issues/42",
        "body": "**Depends on:** #39",
    }
    lookup = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(raw)))
    monkeypatch.setattr("wade.providers.github.run", lookup)
    cli("link", "42")
    reference = {"number": 42, "repository": {"nameWithOwner": "Acme/Client"}}
    github(monkeypatch, [pull(closingIssuesReferences={"nodes": [reference]})])
    assert "prerequisites unknown" in cli("status")
    cached = result("status", "--offline")["coverage"][-1]["at"]
    lookup.side_effect = subprocess.TimeoutExpired(["gh"], 1)
    assert "timed out" in cli("link", "42", ok=False)
    view = result("status")
    [work] = view["work"]
    assert work["pulls"][0]["key"]["number"] == 107 and work["task"]["key"]["task_id"] == "42"
    assert "timed out" in json.dumps(view["coverage"])
    assert result("status", "--offline")["coverage"][-1]["at"] == cached


def test_clickup_dependencies_use_observed_completion(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect()
    request = clickup(monkeypatch)
    get = request.side_effect
    task = get("/api/v2/task/86Ab", timeout=5)
    task["dependencies"] = [{"task_id": "86Ab", "depends_on": "initial"}]
    [task_view] = [w["task"] for w in result("status")["work"] if w["task"]]
    assert task_view["blocked"] is None
    dep = {**task, "dependencies": [], "assignees": [], "id": "initial", "custom_id": None}
    request.side_effect = lambda path, **kw: (
        {"tasks": [task, dep]} if path.endswith("/task") else get(path, **kw)
    )
    assert result("next")["action"] is None
    dep["status"] = {"status": "Closed", "type": "closed"}
    assert result("next")["action"]["task"]["task_id"] == "86Ab"


def test_missing_dependency_keeps_the_linked_task_visible_without_authorizing_a_move(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect()
    request = clickup(monkeypatch)
    get = request.side_effect
    task = get("/api/v2/task/86Ab", timeout=5)
    cli("link", "PAY-142")
    (project / "work.py").touch()
    task["name"] = "New title after linking"
    task["dependencies"] = [{"task_id": "86Ab", "depends_on": "missing"}]

    def page(path: str, **kwargs: Any) -> dict[str, Any]:
        if path.endswith("/task"):
            return {"tasks": []}
        if path.endswith("/missing"):
            raise APIError(403, "PRIVATE DEPENDENCY")
        return get(path, **kwargs)

    request.side_effect = page
    view = result("status")
    [work] = [w for w in view["work"] if w["task"]]
    assert work["task"]["title"] == task["name"]
    assert work["task"]["blocked"] is None and not work["suggestion"]
    assert "PRIVATE DEPENDENCY" not in json.dumps(view)


def test_shared_task_keeps_project_scope_and_requires_fresh_status_per_checkout(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    second = project.parent / "second"
    git("clone", "-q", "--local", str(project), str(second))
    monkeypatch.chdir(second)
    git("remote", "set-url", "origin", ORIGIN)
    github(monkeypatch, [])
    cli(
        "repo",
        "add",
        "--as",
        "other",
        "--provider",
        "clickup",
        "--team-id",
        "workspace",
        "--list-id",
        "list",
        "--token-env",
        "OTHER_CLICKUP",
    )
    monkeypatch.setenv("OTHER_CLICKUP", "SECOND TOKEN")
    cli("link", "86Ab")
    (second / "change").touch()
    [fresh] = [w for w in result("status")["work"] if w["task"]]
    assert fresh["suggestion"] == "In Progress"
    assert "--repo other" in fresh["command"]
    request = github(monkeypatch, [pull()])
    [ready] = [w for w in result("status")["work"] if w["task"]]
    assert ready["suggestion"] == "In Review"
    assert "--repo other" in ready["command"]
    assert "WADE_DECISION" in cli(
        "task", "update", "PAY-142", "--repo", "other", "--status", "In Review", ok=False
    )
    request.side_effect = TimeoutError("Offline")
    [cached] = [w for w in result("status")["work"] if w["task"]]
    assert cached["suggestion"] is None
    request.side_effect = None
    monkeypatch.delenv("OTHER_CLICKUP")
    view = result("today")
    [group] = [w for w in view["work"] if w["task"]]
    assert {row["project"] for row in group["local"]} == {"client", "other"}
    assert group["suggestion"] is None
    assert view["attention"][0]["projects"] == ["client", "other"]
    assert '"path":"change"' not in cli("status", "--repo", "client", "--json")
    assert "SECOND TOKEN" not in files()


def test_two_registered_clones_credit_one_pr_even_when_only_one_links_its_task(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    clickup(monkeypatch)
    connect()
    cli("link", "86Ab")
    request = github(monkeypatch, [pull()])
    second = project.parent / "other clone"
    git("clone", "-q", "--local", str(project), str(second))
    monkeypatch.chdir(second)
    git("remote", "set-url", "origin", ORIGIN)
    cli("repo", "add", "--as", "other")
    (second / "different.py").touch()
    checked = result("status")
    request.assert_called_once()
    [linked] = [w for w in checked["work"] if w["pulls"]]
    assert linked["task"]["custom_id"] == "PAY-142"
    assert len(linked["commits"]) == 1 and len(linked["local"]) == 1
    assert linked["local"][0]["project"] == "client"
    report = result("standup")
    assert sum("PR #107" in row["text"] for row in report["observed"]) == 1
    assert any(
        "other" in row["text"] and "working diff" in row["text"] for row in report["observed"]
    )
    assert "/pull/107" in cli("status", "--repo", "other")
    # A different explicit link in the second clone makes the PR ambiguous.
    (second / "team.md").write_text("## #42 Different job\n")
    cli("repo", "add", "--provider", "markdown", "--tasks-file", "team.md")
    cli("link", "42")
    conflicts = result("status")["work"]
    [unassigned] = [w for w in conflicts if w["pulls"]]
    assert unassigned["task"] is None and unassigned["uncertain"]
    assert all(w["uncertain"] and w["suggestion"] is None for w in conflicts if w["task"])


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
    cli("repo", "add", "--as", "client")
    clickup(monkeypatch, status="Pending")
    cli("link", "86Ab")
    assert result("status")["work"][0]["suggestion"] is None
    (project / "fix.py").touch()
    assert result("status")["work"][0]["suggestion"] == "Coding"
    cli("project", "create", "Payments", "client")
    marked = repo_groups.bound("Payments")
    c = result("status", "--project", marked)["work"][0]["command"]
    assert f"client@{marked}" in c
    c = result("status", "--repo", f"client@{marked}")["work"][0]["command"]
    assert f"client@{marked}" in c
    clickup(monkeypatch, status="On hold")
    assert result("next")["action"] is None
    assert "Blocked" in cli("today")


def link_github_issue(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add")
    raw = {"number": 42, "title": "Fix payment", "html_url": f"{ORIGIN}/issues/42"}
    get = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(raw)))
    monkeypatch.setattr("wade.providers.github.run", get)
    cli("link", "42")
    assert get.call_args.args[0][-1] == "repos/acme/client/issues/42"
    return {
        "number": 42,
        "title": raw["title"],
        "url": raw["html_url"],
        "state": "OPEN",
        "labels": {"nodes": []},
        "assignees": {"nodes": [{"login": "dev"}]},
        "blockedBy": {"nodes": []},
    }


def test_matching_github_issue_and_browser_pr_are_one_choice_ahead_of_blocked_work(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = link_github_issue(monkeypatch)
    cli("park")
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
    issue["blockedBy"] = {"nodes": [], "pageInfo": {"hasNextPage": True}}
    github(monkeypatch, [pr], [issue])
    assert "prerequisites unknown" in cli("status")


@pytest.mark.parametrize("other_clone", [False, True])
def test_old_closing_reference_does_not_mask_the_pr_for_a_reopened_issue(
    project: Path, monkeypatch: pytest.MonkeyPatch, other_clone: bool
) -> None:
    if other_clone:
        # An earlier registration can observe both PRs without the task link.
        other = str(project.parent / "other")
        git("clone", "-q", "--local", str(project), other)
        git("-C", other, "remote", "set-url", "origin", ORIGIN)
        git("-C", other, "switch", "-qc", "unrelated")
        cli("repo", "add", other, "--as", "other")
    issue = link_github_issue(monkeypatch)
    refs = {"nodes": [{"number": 42, "repository": {"nameWithOwner": "Acme/Client"}}]}
    yesterday = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    old = pull(
        state="CLOSED", createdAt=yesterday, closedAt=yesterday, closingIssuesReferences=refs
    )
    git("commit", "--allow-empty", "-qm", "fix: retry")
    current = pull(
        108, state="MERGED", mergedAt=datetime.now(UTC).isoformat(), closingIssuesReferences=refs
    )
    github(monkeypatch, [current, old], [issue])
    [task] = [row for row in result("status")["work"] if row["task"]]
    assert task["suggestion"] == "closed" and "--pr 108" in task["command"]
    # Earlier work on another branch may be part of a multi-PR delivery.
    old["headRefName"] = "part-one"
    github(monkeypatch, [current, old], [issue])
    [task] = [row for row in result("status")["work"] if row["task"]]
    assert len(task["pulls"]) == 2 and not task["suggestion"]


def test_conflicting_github_links_cannot_attach_a_browser_pr(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link_github_issue(monkeypatch)
    cli("park")
    reference = {"number": 43, "repository": {"nameWithOwner": "Acme/Client"}}
    github(monkeypatch, [pull(closingIssuesReferences={"nodes": [reference]})])
    assert "ambiguous" in cli("status")
    error = cli("resume", "--pr", "107", ok=False)
    assert "wade status --offline" in error and "wade park" not in error
    assert result("resume")["checkpoint"]["links"]["pr"] is None


def test_standalone_clickup_approval_readback_and_retry(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shlex

    from tests.integration.test_activity import fire
    from wade.services import approval

    git("remote", "add", "origin", ORIGIN)
    (project / ".wade.yml").write_text(
        "version: 3\nprovider:\n  name: clickup\n  api_token_env: CLIENT_CLICKUP\n"
        "  settings: {team_id: workspace, list_id: list}\n"
        "  status_aliases: {in_review: [QA, In Review]}\n"
    )
    cli("repo", "add", "--as", "client")
    request = clickup(monkeypatch)
    cli("link", "PAY-142")
    get_count = request.call_count

    def edit(index: int) -> str | None:
        return fire(
            "claude",
            "PostToolUse",
            tool_name="Edit",
            tool_use_id=str(index),
            tool_input={"file_path": f"file {index}.py"},
        )

    assert all(edit(i) is None for i in range(4))
    assert "wade today" in (edit(4) or "")
    assert all(edit(i) is None for i in range(5, 20))
    assert request.call_count == get_count
    github(monkeypatch, [])

    def linked() -> dict[str, Any]:
        [item] = [w for w in result("today")["work"] if w["task"]]
        return item

    work = linked()
    assert work["suggestion"] == "In Progress"
    assert edit(20) is None
    approve = Mock(return_value=False)
    monkeypatch.setattr(approval, "confirm_action", approve)
    assert "Snoozed" in cli(*shlex.split(work["command"])[1:], "--snooze")
    assert not approve.called and linked()["suggestion"] is None
    assert "dismissed" in cli(*shlex.split(work["command"])[1:])
    assert linked()["suggestion"] is None
    assert edit(21) is None

    github(monkeypatch, [pull()])
    ready = linked()
    assert ready["suggestion"] == "QA"
    assert "PR #107 ready" in cli("today") and "wade task update PAY-142" in cli("status")
    assert edit(22) and edit(23) is None
    raw = request("/api/v2/task/86Ab", timeout=1)
    writes = []

    def lost(path: str, *, json: dict[str, str]) -> None:
        writes.append((path, json))
        raw["status"]["status"] = json["status"]
        raise TimeoutError("PRIVATE TOKEN")

    monkeypatch.setattr(HTTPClient, "put", Mock(side_effect=lost))
    approve.return_value = True
    command = ("task", "update", "PAY-142", "--repo", "client", "--status", "In Review")
    monkeypatch.chdir(project.parent)
    assert "Verified PAY-142 · QA" in cli(*command)
    assert "Already QA" in cli(*command)
    assert writes == [("/api/v2/task/86Ab", {"status": "QA"})]
    assert approve.call_count == 2 and "to 'QA'" in approve.call_args.args[0]
    assert not linked()["suggestion"]
    assert "PRIVATE TOKEN" not in files() and "PRIVATE TASK" not in files()
    monkeypatch.chdir(project)
    assert edit(24) is None
    github(monkeypatch, [pull(isDraft=True)])
    assert linked()["suggestion"] == "In Progress"


@pytest.mark.parametrize("event", ["unlink", "draft", "block", "exclude", "lost", "moved"])
def test_status_move_rechecks_link_task_and_pr_after_the_answer(
    project: Path, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    from wade.services import approval

    git("remote", "add", "origin", ORIGIN)
    request = clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    github(monkeypatch, [pull()])
    args = ("task", "update", "PAY-142", "--repo", "client", "--status", "In Review")
    pending = runner.invoke(app, args, input="y\n")
    assert pending.exit_code == 1
    assert "WADE_DECISION" in pending.output and "wade task update PAY-142" in pending.output
    assert "In Review" in pending.output and "pull/107" in pending.output
    cli(*args, "--comment", "no", ok=False)
    cli(*args, "--yes", ok=False)

    def change(*_: str) -> bool:
        if event == "unlink":
            daily_sources.link(project, None)
        elif event == "draft":
            github(monkeypatch, [pull(isDraft=True)])
        elif event == "block":
            request("/api/v2/task/86Ab", timeout=1)["status"]["status"] = "Blocked"
        elif event == "exclude":
            (project / ".wade.yml").write_text("exclude: {lists: [list]}\n")
        elif event == "moved":
            request("/api/v2/task/86Ab", timeout=1)["list"]["id"] = "different"
        else:
            request.side_effect = TimeoutError
        return True

    monkeypatch.setattr(approval, "confirm_action", change)
    output = cli(*args, ok=False)
    assert "PRIVATE" not in output


def test_status_never_uses_ambiguous_or_unconfirmed_values(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.services import approval

    (project / ".wade.yml").write_text(
        "version: 3\nprovider:\n  name: clickup\n  api_token_env: CLIENT_CLICKUP\n"
        "  settings: {team_id: workspace, list_id: list}\n"
        "  status_aliases: {in_progress: [Coding], blocked: [Coding]}\n"
    )
    cli("repo", "add", "--as", "client")
    clickup(monkeypatch)
    cli("link", "86Ab")
    (project / "fix").touch()
    command = ("task", "update", "86Ab", "--status")
    assert "Ambiguous" in cli("today")
    assert "Ambiguous" in cli(*command, "Coding", ok=False)
    (project / ".wade.yml").write_text(
        (project / ".wade.yml").read_text().replace(", blocked: [Coding]", "")
    )
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    send = Mock(side_effect=APIError(429, "PRIVATE TOKEN"))
    monkeypatch.setattr(HTTPClient, "put", send)
    output = cli(*command, "Coding", ok=False)
    assert "did not confirm" in output and "PRIVATE" not in output
    send.assert_called_once()


def test_partial_pr_comments_and_missing_team_leave_review_metadata_usable(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    item = review(107, submitted=datetime.now(UTC), mine=True)
    item.update(
        author={"login": "dev", "__typename": "User"},
        commit={"oid": git("rev-parse", "HEAD")},
        onBehalfOf={"nodes": [None]},
    )
    row = pull(
        107,
        reviews={"nodes": [item]},
        comments={"nodes": [], "pageInfo": {"hasPreviousPage": True}},
    )
    github(monkeypatch, [row])
    report = cli("standup")
    assert "#107" in report and "partial comments" in report


def test_a_pr_without_a_task_is_known_by_its_title(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    merged = {"state": "MERGED", "mergedAt": datetime.now(UTC).isoformat()}
    github(monkeypatch, [pull(title="Retry the checkout", **merged)])
    [line] = result("standup")["observed"]
    assert line["text"].startswith("Retry the checkout · ") and "PR #107 merged" in line["text"]
    assert "PR #107 · Retry the checkout" in cli("status")
    # An offline copy saved by an earlier version has no title.
    [saved] = (Path.home() / ".wade").rglob("observations/*/github.json")
    record = json.loads(saved.read_text())
    del record["feed"]["pulls"][0]["title"], record["feed"]["pulls"][0]["merge_state"]
    saved.write_text(json.dumps(record))
    assert "PR #107" in cli("status", "--offline")


@pytest.mark.parametrize(
    ("case", "gap"),
    [
        ("older ended PRs", None),
        ("an open PR is left out", "partial pull requests"),
        ("more PRs from today", "partial pull requests"),
        ("earlier commits", None),
        ("more commits from today", "partial PR commits"),
        ("discussion of an ended PR", None),
        ("threads on my open PR", "partial review threads"),
        ("threads on another PR", None),
        ("comments on my open PR", "partial comments"),
    ],
)
def test_a_limit_is_mentioned_only_when_it_can_hide_something(
    project: Path, monkeypatch: pytest.MonkeyPatch, case: str, gap: str | None
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    now = datetime.now(UTC)
    before = (now - timedelta(days=2)).isoformat()
    more = {"hasNextPage": True}
    ended = {"state": "MERGED", "mergedAt": before, "updatedAt": before}
    mine, last = pull(updatedAt=now.isoformat()), pull(106, headRefName="done", **ended)
    pages = ("ended",)
    if case == "an open PR is left out":
        pages = ("open", "ended")
    elif case == "more PRs from today":
        last["updatedAt"] = now.isoformat()
    elif "commits" in case:
        at = before if case == "earlier commits" else now.isoformat()
        commit = {"commit": {"oid": git("rev-parse", "HEAD"), "committedDate": at}}
        mine["changes"] = {"nodes": [commit], "pageInfo": {"hasPreviousPage": True}}
    elif case == "discussion of an ended PR":
        last["reviewThreads"]["pageInfo"] = last["comments"]["pageInfo"] = more
    elif "threads" in case:
        mine["viewerDidAuthor"] = case == "threads on my open PR"
        mine["reviewThreads"]["pageInfo"] = more
    elif case == "comments on my open PR":
        old = {"author": {"login": "peer"}, "body": "", "createdAt": before}
        mine["comments"] = {"nodes": [old], "pageInfo": {"hasPreviousPage": True}}
    github(monkeypatch, [mine, last], more=pages)
    [source] = [s for s in result("status")["coverage"] if s["source"] == "github"]
    assert source["state"] == "current" and source["gaps"] == ([gap] if gap else [])


def test_a_removed_checkout_leaves_only_the_work_it_did(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    commits = {}
    for name, place in (("published", ["--detach"]), ("kept", ["-b", "kept"])):
        folder = project.parent / name
        git("worktree", "add", "-q", *place, str(folder))
        (folder / f"{name}.py").touch()
        git("-C", str(folder), "add", ".")
        git("-C", str(folder), "commit", "-qm", f"fix: {name}")
        commits[name] = git("-C", str(folder), "rev-parse", "HEAD")
    pr = pull(
        headRefName="published",
        headRefOid=commits["published"],
        changes={"nodes": [{"commit": {"oid": commits["published"]}}]},
    )
    github(monkeypatch, [pr])
    result("status")
    for name in commits:
        git("worktree", "remove", "--force", str(project.parent / name))
    work = result("status")["work"]
    assert not any(row["location"]["branch"] is None for w in work for row in w["local"])
    [published] = [w for w in work if w["pulls"]]
    assert commits["published"] in [c["location"]["head"] for c in published["commits"]]
    # Nobody published this commit. Its branch still says where it was made.
    [kept] = [w for w in work if any(r["location"]["branch"] == "kept" for r in w["local"])]
    assert [c["location"]["head"] for c in kept["commits"]] == [commits["kept"]]


def test_only_an_approved_mergeable_pr_is_suggested(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    approved = pull(reviewDecision="APPROVED", mergeStateStatus="CLEAN")
    blocked = [
        {"reviewDecision": None},
        {"reviewDecision": "REVIEW_REQUIRED"},
        {"mergeStateStatus": "BLOCKED"},
        {"mergeStateStatus": "UNKNOWN"},
        {"isDraft": True},
        {"viewerDidAuthor": False},
        {"reviewThreads": {"nodes": [{"isResolved": False, "isOutdated": False}]}},
    ]
    rows = [approved]
    for number, change in enumerate(blocked, start=108):
        # Keep the other author's PR visible so the merge decision is exercised.
        if change.get("viewerDidAuthor") is False:
            change["reviews"] = {"nodes": [review(number, submitted=datetime.now(UTC), mine=True)]}
        rows.append(
            {
                **approved,
                "id": f"pr-{number}",
                "number": number,
                "url": f"{ORIGIN}/pull/{number}",
                "headRefName": f"feature/{number}",
                **change,
            }
        )
    github(monkeypatch, rows)
    view = result("status")
    assert {p["key"]["number"] for work in view["work"] for p in work["pulls"]} == {
        row["number"] for row in rows
    }
    reasons = [a["reason"] for a in view["attention"]]
    assert [r for r in reasons if "is ready to merge" in r] == ["PR #107 is ready to merge"]


def test_an_offline_copy_read_for_a_later_day_says_so(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    cli("repo", "add", "--as", "client")
    github(monkeypatch, [pull()])
    cli("status")
    yesterday = datetime.now().astimezone().date() - timedelta(days=1)
    assert "read for a later day" not in cli("standup", "--offline")
    assert "read for a later day" in json.dumps(
        daily.collect(day=yesterday, offline=True).model_dump(mode="json")["coverage"]
    )


def test_clickup_and_local_work_cannot_spend_github_refresh_time(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    connect()
    clickup_request = clickup(monkeypatch)
    github_request = github(monkeypatch, [pull()])
    monkeypatch.setenv("WADE_CLICKUP_TIMEOUT_SECONDS", "6")
    monkeypatch.setenv("WADE_GITHUB_TIMEOUT_SECONDS", "12")
    # No sleeping or live network. Earlier work took 5s and a 7.6s PR query still fits.
    now = 100.0
    clock = Mock()
    clock.monotonic.side_effect = lambda: now
    for module in (daily, daily_sources, daily.provider):
        monkeypatch.setattr(module, "time", clock)
    get = clickup_request.side_effect

    def slow(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal now
        now += 2.5
        return get(*args, **kwargs)

    clickup_request.side_effect = slow
    view = daily.collect()
    assert [call.kwargs["timeout"] for call in clickup_request.call_args_list] == [6, 3.5]
    assert github_request.call_args.kwargs["timeout"] == 12
    assert all(read.state == "current" for read in view.coverage)
    monkeypatch.setenv("WADE_GITHUB_TIMEOUT_SECONDS", "infinite")
    assert daily_sources.refresh_seconds(ProviderID.GITHUB) == 10


def test_refresh_failure_reasons_are_specific_and_private(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", ORIGIN)
    connect()
    tracker = clickup(monkeypatch)
    gh = github(monkeypatch, [])
    daily.collect()
    for stderr, reason, error in (
        ("dial tcp: i/o timeout", "timed out", TimeoutError()),
        ("error connecting to api.github.com", "connection failed", ConnectionError()),
        ("Bad credentials (HTTP 401)", "authentication failed", APIError(401, "PRIVATE")),
        ("HTTP 403", "access denied", APIError(403, "PRIVATE")),
        ("rate limit exceeded (HTTP 403)", "rate limit", APIError(429, "PRIVATE")),
    ):
        tracker.side_effect = error
        gh.return_value = subprocess.CompletedProcess([], 1, "", stderr + " PRIVATE")
        view = daily.collect()
        failures = [reading for reading in view.coverage if reading.state == "cached"]
        assert {item.source for item in failures} == {"github", "clickup"}
        assert all(reason in item.gaps[0] for item in failures)
        assert "PRIVATE" not in view.model_dump_json()

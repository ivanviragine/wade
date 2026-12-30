"""Exercise GitHub review and merge contracts with a real bare origin and isolated HOME."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from tests.integration import test_delivery, test_delivery_status, test_feedback
from tests.integration.delivery_project import PR, fake_writer, git
from tests.integration.test_delivery import CONFIG, SUBMIT, Host, change_base, invoke
from wade.cli.main import app
from wade.git import candidate
from wade.models.continuity import PullRequestKey
from wade.models.published import PullHealth
from wade.models.recipe import ReviewChoice
from wade.models.run import Pull, Run
from wade.providers import delivery as github
from wade.providers import published
from wade.services import approval
from wade.services.delivery import records
from wade.ui import prompts

host = test_delivery.host
REAL_CONFIRM = approval.confirm_action
REAL_CAN_CONFIRM = approval.can_confirm

REVIEW = ("review", "pr", "--pr", "107")
MERGE = ("merge", "--pr", "107")
NOW = "2026-12-10T09:00:00Z"


class GitHub:
    def __init__(self, host: Host) -> None:
        self.host = host
        self.requests: list[dict[str, Any]] = []
        self.reviews: list[dict[str, Any]] = []
        self.comments: list[dict[str, Any]] = []
        self.pending: list[dict[str, Any]] = []
        self.threads: list[dict[str, Any]] = []
        self.decision: str | None = None
        self.ci = "SUCCESS"
        self.state = "CLEAN"
        self.truncated = False
        self.drop = ""
        self.real_merge = True

    def codex(self, head: str, *, clean: bool = True, bot: bool = True) -> None:
        payload = json.dumps(
            {
                "code_review": {
                    "commit_sha": head,
                    "status": "completed",
                    "has_any_findings": not clean,
                    "has_unresolved_findings": not clean,
                }
            }
        )
        self.comments.append(
            {
                "author": {
                    "__typename": "Bot" if bot else "User",
                    "login": "chatgpt-codex-connector",
                },
                "createdAt": NOW,
                "body": "<!-- codex-review-state:v1 " + payload + " -->",
            }
        )

    def review(self, login: str, head: str, state: str = "APPROVED", *, team: str = "") -> None:
        self.reviews.append(
            {
                "state": state,
                "submittedAt": NOW,
                "commit": {"oid": head},
                "author": {"__typename": "User", "login": login},
                "onBehalfOf": {"nodes": [{"combinedSlug": team}] if team else []},
            }
        )

    def __call__(self, args: list[str], *, input_text: str, timeout: int) -> Mock:
        payload = json.loads(input_text)
        query = payload["query"]
        data = payload["variables"].get("input", {})
        host = self.host
        result: dict[str, Any]
        if "collaborators(" in query:
            login = payload["variables"]["login"]
            assert "collaborators(first:1,login:$login)" in query
            nodes = [{"login": login}] if login != "absent" else []
            if login == "invisible":
                nodes = None
            result = {"viewer": {"login": "me"}, "repository": {"collaborators": {"nodes": nodes}}}
            return Mock(stdout=json.dumps({"data": result}))
        if "organization(login:" in query:
            assert payload["variables"]["owner"] == "example"
            result = {
                "organization": {
                    "team": {
                        "combinedSlug": "example/dev",
                        "repositories": {"nodes": [None, {"nameWithOwner": "example/test"}]},
                    }
                }
            }
            return Mock(stdout=json.dumps({"data": result}))
        if "addComment(" in query:
            assert data["subjectId"] == "pr"
            self.requests.append(data)
            self.comments.append(
                {"body": data["body"], "createdAt": NOW, "author": {"login": "me"}}
            )
            op = "addComment"
            result = {op: {"commentEdge": {"node": {"id": "note"}}}}
        elif "requestReviewsByLogin(" in query:
            assert data["union"] is True and data["pullRequestId"] == "pr"
            self.requests.append(data)
            self.pending.extend({"requestedReviewer": {"login": u}} for u in data["userLogins"])
            self.pending.extend(
                {"requestedReviewer": {"combinedSlug": t}} for t in data["teamSlugs"]
            )
            op = "requestReviewsByLogin"
            result = {op: {"pullRequest": {"id": "pr"}}}
        elif "mergePullRequest(" in query:
            assert data == {
                "pullRequestId": "pr",
                "mergeMethod": "MERGE",
                "expectedHeadOid": self.head,
            }
            self.requests.append(data)
            if self.real_merge:
                test_delivery_status.merge(host)
            op = "mergePullRequest"
            result = {op: {"pullRequest": {"id": "pr", "merged": True}}}
        else:
            response = host.request(args, input_text=input_text, timeout=timeout)
            if "mergeStateStatus" not in query:
                return response
            doc = json.loads(response.stdout)
            repo = doc["data"]["repository"]
            repo.update(
                id="repo",
                mergeCommitAllowed=True,
                squashMergeAllowed=True,
                rebaseMergeAllowed=False,
            )
            pinned_base = host.pull.get("baseRefOid")
            repo["pullRequest"].update(
                author={"login": "Me"},
                baseRefOid=pinned_base or candidate.branch_tip(host.root, "integration"),
                reviewDecision=self.decision,
                mergeStateStatus=self.state,
                mergeable="MERGEABLE",
                reviewRequests={"pageInfo": {"hasNextPage": False}, "nodes": self.pending},
                reviews={"pageInfo": {"hasPreviousPage": False}, "nodes": self.reviews},
                comments={"pageInfo": {"hasPreviousPage": self.truncated}, "nodes": self.comments},
                reviewThreads={"pageInfo": {"hasNextPage": False}, "nodes": self.threads},
                commits={
                    "nodes": [
                        {
                            "commit": {
                                "oid": self.head,
                                "committedDate": NOW,
                                "statusCheckRollup": {"state": self.ci},
                            }
                        }
                    ]
                },
            )
            return Mock(stdout=json.dumps(doc))
        if self.drop == op:
            raise subprocess.TimeoutExpired(args, timeout)
        return Mock(stdout=json.dumps({"data": result}))

    @property
    def head(self) -> str:
        return str(self.host.pull["headRefOid"])


@pytest.fixture
def site(host: Host, monkeypatch: pytest.MonkeyPatch) -> GitHub:
    site = GitHub(host)
    monkeypatch.setattr(github, "run", site)
    return site


def deliver(
    site: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    *,
    reviewers: str = "bots: [codex]",
    required: bool = True,
    automatic: bool = False,
    edit: bool = False,
    quick: bool = False,
) -> Run:
    host = site.host
    project = "project:\n"
    if required:
        project += "  required_reviews: [pr_review]\n"
    if automatic:
        project += "  automatic_bots: [coderabbit]\n"
    settings = CONFIG.replace("project:\n", project)
    settings += "\nrecipes:\n  defaults:\n    pr_review: {runner: github, " + reviewers + "}\n"
    change_base(host, ".wade.yml", settings)
    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first\n")
    if edit:
        monkeypatch.setattr(prompts, "is_tty", lambda: True)
        monkeypatch.setattr(prompts, "select", lambda *a: 0)
        monkeypatch.setattr(
            prompts, "multi_select", lambda _, names, checked: list(range(len(names)))
        )
    args = ["--edit"] if edit else []
    if not quick:
        args += ["--recipe", "feature", "--use-brief"]
    out = invoke("implement", "42", *args)
    assert "Ready for review" in out, out
    run = host.saved()
    assert run.phase == "published" and run.head == site.head
    return run


def test_group_once_and_automatic_bot_observed_without_a_trigger(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    site.pending.append({"requestedReviewer": {"login": "pat"}})
    run = deliver(
        site,
        monkeypatch,
        reviewers="bots: [codex, coderabbit], reviewers: [pat, bob, example/dev]",
        automatic=True,
    )
    assert host.prompt.call_count == 2
    handoff = json.loads((host.root.parent / "first").read_text())["message"]
    assert "Close the writer" in handoff and "GitHub" in handoff
    assert run.reply and "Close the writer" not in run.reply.message
    assert [op.get("userLogins") for op in site.requests] == [["bob"], None]
    assert site.requests[0]["teamSlugs"] == ["example/dev"]
    assert site.requests[1]["body"].startswith("@codex review")
    assert site.head in site.requests[1]["body"]
    report = json.loads(invoke(*REVIEW, "--json"))
    assert report["rounds"] == 1 and report["limit"] == 1 and not report["actions"]
    assert "coderabbit" in report["missing"] and "body" not in report
    assert "No additional" in invoke(*REVIEW, "--request")
    assert len(site.requests) == 2 and host.prompt.call_count == 2
    assert records.pr_budget(PR, None).heads == (run.head,)
    assert host.mutations == ["createPullRequest"]


@pytest.mark.parametrize("quick", [False, True])
def test_automatic_bot_has_a_status_command_without_a_request(
    site: GitHub, monkeypatch: pytest.MonkeyPatch, quick: bool
) -> None:
    run = deliver(
        site,
        monkeypatch,
        reviewers="bots: [coderabbit]",
        automatic=True,
        required=not quick,
        quick=quick,
    )
    handoff = json.loads((site.host.root.parent / "first").read_text())["message"]
    assert "GitHub review status" in handoff and "Close the writer" not in handoff
    assert run.reply and run.reply.message == handoff
    assert not site.requests and not records.pr_budget(PR, None).heads


def test_lost_response_does_not_republish_or_ping_again(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.drop = "requestReviewsByLogin"
    deliver(site, monkeypatch, reviewers="bots: [codex], reviewers: [pat]")
    assert len(site.requests) == 1
    site.drop = "addComment"
    lost = invoke(*REVIEW, "--request")
    assert "unconfirmed" in lost and "wade review pr" in lost and "--request" not in lost
    site.comments.clear()
    assert "unconfirmed" in invoke(*REVIEW, "--request")
    site.host.pull["state"] = "CLOSED"
    closed = invoke(*REVIEW)
    assert "codex request unconfirmed" in closed and "retry" not in closed
    assert "Waiting for" not in closed and "--request" not in closed
    assert len(site.requests) == 2
    assert site.host.mutations == ["createPullRequest"]
    assert len(records.pr_budget(PR, None).heads) == 1


def test_request_approval_and_existing_triggers(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    deliver(site, monkeypatch, required=False, quick=True)
    host.prompt.assert_called_once()
    handoff = json.loads((host.root.parent / "first").read_text())["message"]
    assert "Close the writer" not in handoff and "GitHub review status" not in handoff
    assert not site.requests
    assert json.loads(invoke(*REVIEW, "--request", "--json"))["rounds"] == 0
    with monkeypatch.context() as context:
        context.setattr(approval, "confirm_action", lambda *a: False)
        assert "declined" in invoke(*REVIEW, "--request")
    site.comments.append({"author": {"login": "pat"}, "body": "@codex review", "createdAt": NOW})
    assert "No additional" in invoke(*REVIEW, "--request")
    assert not site.requests and not records.pr_budget(PR, None).heads
    site.comments.clear()
    host.pull["isDraft"] = True
    assert "Draft" in invoke(*REVIEW, "--request")
    assert not site.requests and not records.pr_budget(PR, None).heads


def test_merge_requires_live_named_evidence_and_host_rules(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    run = deliver(site, monkeypatch, reviewers="bots: [codex], reviewers: [pat, example/dev]")
    host.prompt.reset_mock()
    site.codex("0" * 40)
    site.codex(site.head, bot=False)
    site.review("pat", site.head, "COMMENTED")
    site.review("dev", site.head, team="other/dev")
    assert "codex" in invoke(*MERGE, code=1)
    site.codex(site.head)
    site.review("Pat", site.head)
    site.review("dev", site.head, team="example/dev")
    assert json.loads(invoke(*MERGE, "--json"))["blockers"] == []
    site.threads = [{"isResolved": False}]
    assert "conversations" in invoke(*MERGE, code=1)
    site.threads = []
    site.ci = "PENDING"
    assert "PENDING" in invoke(*MERGE, code=1)
    site.ci = "SUCCESS"
    site.state = "BLOCKED"
    assert "GitHub's rules block the merge" in invoke(*MERGE, code=1)
    site.state = "CLEAN"
    site.decision = "REVIEW_REQUIRED"
    assert "REVIEW_REQUIRED" in invoke(*MERGE, code=1)
    site.decision = "APPROVED"
    site.truncated = True
    assert "Partial" in invoke(*MERGE, code=1)
    site.truncated = False
    host.prompt.assert_not_called()
    host.prompt.return_value = False
    assert "declined" in invoke(*MERGE)
    assert run.head in host.prompt.call_args.args[0]
    assert host.pull["state"] == "OPEN"


def test_preapproved_request_merge_and_task_close_only_after_verified_delivery(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    run = deliver(site, monkeypatch, edit=True)
    assert len(site.requests) == 1 and "Request @codex review" in host.prompt.call_args.args[0]
    host.prompt.assert_called_once()
    site.codex(site.head)
    site.drop = "mergePullRequest"
    preview = invoke(*MERGE, "--preview")
    assert "integration" in preview and "MERGE" in preview
    assert host.pull["state"] == "OPEN" and len(site.requests) == 1
    assert "Merged" in invoke(*MERGE)
    launch, merge = host.prompt.call_args_list
    assert "to 'closed' after full merge" in launch.args[0]
    assert "Merge " in merge.args[0]
    assert len(site.requests) == 2
    assert "state: closed" in (host.root / "ISSUES.md").read_text()
    assert "Already merged" in invoke(*MERGE)
    assert len(site.requests) == 2
    assert "Removed" in invoke(*MERGE, "--cleanup")
    assert not run.checkout.exists() and records.load(run.common, run.id).head == run.head
    assert git(host.root, "branch", "--show-current") == "trunk"
    assert candidate.branch_tip(run.root, "integration") == run.head
    assert candidate.branch_tip(run.root, "trunk") != run.head


def test_worktree_commands_follow_a_managed_checkout_until_verified_cleanup(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    host = site.host
    before = list(site.requests)
    rows = json.loads(invoke("worktree", "list", "--json"))
    row = next(item for item in rows if item["task"] == "42")
    assert (row["pr"], row["run_id"], row["phase"]) == (107, run.id, "published")
    for selector in (run.branch, "42", str(run.checkout)):
        assert invoke("cd", selector).strip() == str(run.checkout)

    command = ("worktree", "remove", "42")
    host.prompt.reset_mock()
    assert "Cannot verify" in invoke(*command, code=1)
    host.prompt.assert_not_called()
    assert run.checkout.exists()
    test_delivery_status.merge(host)
    with monkeypatch.context() as patch:
        patch.setattr(approval, "confirm_action", REAL_CONFIRM)
        patch.setattr(approval, "can_confirm", lambda: False)
        guidance = invoke(*command, code=1)
        assert "wade worktree remove" in guidance and str(run.checkout) in guidance
        assert "wade merge" not in guidance
    assert run.checkout.exists()
    assert "Removed" in invoke(*command)
    host.prompt.assert_called_once()
    assert not run.checkout.exists()
    assert "Select one checkout" in invoke("cd", "42", code=1)
    assert site.requests == before


def test_a_later_park_preserves_the_open_pr_and_its_review_status(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    monkeypatch.chdir(run.checkout)
    git(run.checkout, "commit", "--allow-empty", "-m", "Try a manual follow-up")
    invoke("park", "--next", "Check the follow-up")
    for args in (("status",), ("today", "--offline")):
        rows = json.loads(invoke(*args, "--json"))["work"]
        (published,) = [w for w in rows if any(p["key"]["number"] == 107 for p in w["pulls"])]
        assert "codex" in published["waiting_for"]
        assert any(r["delivery"] and r["delivery"]["run_id"] == run.id for r in published["local"])
        (parked,) = [w for w in rows if any(r["checkpoint"] for r in w["local"])]
        assert not parked["task"] and not parked["pulls"]
        assert not parked["local"][0]["delivery"]
    assert len(site.requests) == 1


def test_reusing_a_branch_for_other_work_does_not_reuse_its_task(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.register(monkeypatch)
    git(run.checkout, "commit", "--allow-empty", "-m", "Start separate work on the same branch")
    assert invoke("cd", run.branch).strip() == str(run.checkout)
    rows = json.loads(invoke("worktree", "list", "--json"))
    row = next(item for item in rows if item["path"] == str(run.checkout))
    assert row["task"] is row["pr"] is row["run_id"] is None
    assert "Select one checkout" in invoke("cd", "42", code=1)
    monkeypatch.chdir(run.checkout)
    invoke("park", "--next", "Check the follow-up")
    site.host.pull.update(
        number=108,
        url="https://github.com/example/test/pull/108",
        headRefOid=git(run.checkout, "rev-parse", "HEAD"),
    )
    test_delivery_status.github_view(site.host, monkeypatch)
    new = json.loads(invoke("resume", "--pr", "108", "--json"))
    assert new["checkpoint"]["links"]["task"] is None
    assert new["checkpoint"]["links"]["pr"]["number"] == 108
    assert json.loads(invoke("resume", "--pr", "107", "--offline", "--json"))["id"] == run.id


def test_recreated_checkout_at_same_commit_does_not_inherit_cleanup(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.merge(site.host)
    git(run.root, "worktree", "remove", str(run.checkout))
    git(run.root, "worktree", "add", str(run.checkout), run.branch)
    assert git(run.checkout, "rev-parse", "HEAD") == run.head
    site.host.prompt.reset_mock()
    assert invoke("cd", run.branch).strip() == str(run.checkout)
    assert "Select one checkout" in invoke("cd", "42", code=1)
    invoke("worktree", "remove", run.branch, code=1)
    assert "preserved" in invoke(*MERGE, "--cleanup")
    site.host.prompt.assert_not_called()
    assert run.checkout.exists()


def test_cleanup_preserves_unreadable_recovery_evidence(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.merge(site.host)
    site.host.prompt.reset_mock()
    key = hashlib.sha256(str(run.checkout).encode()).hexdigest()
    marker = run.common / ".wade/review-recovery" / f"{key}.json"
    marker.parent.mkdir(exist_ok=True)
    marker.write_text("interrupted write")
    assert "incomplete recovery" in invoke(*MERGE, "--cleanup")
    assert run.checkout.exists() and marker.read_text() == "interrupted write"
    site.host.prompt.assert_not_called()


def other_checkout(root: Path) -> Path:
    other = root.parent / "another clone"
    git(root, "init", "-q", str(other))
    git(other, "remote", "add", "origin", test_delivery.URL)
    return other


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_finished_pr_shows_review_history_without_open_pr_advice(
    site: GitHub, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    run = deliver(site, monkeypatch)
    site.review("pat", run.head, "APPROVED")
    other = other_checkout(run.root)
    with monkeypatch.context() as context:
        context.chdir(other)
        assert "Adopt this PR" in invoke(*REVIEW)
        assert "Adopt this PR" in invoke(*MERGE, "--preview", code=1)

    if state == "MERGED":
        test_delivery_status.merge(site.host)
    else:
        site.host.pull.update(state="CLOSED", isDraft=True)
    site.host.prompt.reset_mock()
    for checkout in (run.root, other):
        monkeypatch.chdir(checkout)
        view = json.loads(invoke(*REVIEW, "--json"))
        assert view["state"] == state.lower()
        assert view["reviews"][0]["name"] == "pat"
        assert not view["actions"] and not view["magoo_available"]
        assert view["missing"] == ["codex"]
        if checkout == other:
            refused = CliRunner().invoke(app, [*REVIEW, "--request"])
            assert refused.exit_code == 1 and "confirmed delivery" in refused.stderr
            assert "pat" in refused.stdout and refused.output.count("No linked delivery") == 1
        output = invoke(*REVIEW)
        assert "Adopt this PR" not in output and "Waiting for" not in output
        assert "wait until ready" not in output
        assert "No passing result for this revision   codex" in output
        preview = invoke(*MERGE, "--preview", code=int(checkout == other))
        assert state.lower() in preview and "Adopt this PR" not in preview
        assert "Waiting for" not in preview
    assert len(site.requests) == 1
    site.host.prompt.assert_not_called()


def test_recreated_repository_can_publish_with_its_own_review_round(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = Pull(
        key=PR,
        node_id="original",
        url="https://github.com/example/test/pull/107",
        branch="previous",
        head="a" * 40,
        base="main",
        body="",
        state="MERGED",
        draft=False,
    )
    choice = ReviewChoice(runner="github", max_rounds=1, reviewers=("alice",))
    original = records.pr_budget(previous, choice, spend_on=previous.head)
    run = deliver(site, monkeypatch)
    current = github.read(PR)
    assert current.node_id != previous.node_id
    assert records.pr_budget(current, None).heads == (run.head,)
    view = json.loads(invoke("resume", "--pr", "107", "--offline", "--json"))
    assert view["pr_review"]["heads"] == [run.head]
    assert view["pr_review"]["bots"] == ["codex"]
    stats = json.loads(invoke("stats", "--offline", "--json"))
    assert stats["samples"][0]["reviews"][-1]["rounds"] == 1
    assert len(site.requests) == 1
    assert records.pr_budget(previous, None) == original


def test_another_pr_at_the_same_address_cannot_inherit_local_review_history(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    monkeypatch.chdir(other_checkout(run.root))
    assert json.loads(invoke(*REVIEW, "--json"))["rounds"] == 1
    site.host.pull["id"] = "replacement"
    site.comments.clear()
    current = json.loads(invoke(*REVIEW, "--json"))
    assert not current["rounds"] and not current["missing"] and not current["actions"]
    assert not records.pr_budget(github.read(PR), run.preview.recipe.pr_review).heads
    site.host.pull["id"] = "pr"
    assert json.loads(invoke(*REVIEW, "--json"))["rounds"] == 1


def test_interrupted_first_pr_readback_reserves_the_run_until_resume(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first\n")
    with monkeypatch.context() as interrupted:
        interrupted.setattr(github, "read", Mock(side_effect=ValueError("Lost PR readback")))
        assert "Lost PR readback" in invoke("implement", "42")
    pending = host.saved()
    assert pending.pr == PR and not pending.publication.confirmed
    assert pending.phase != "published"

    monkeypatch.setattr(github, "threads", lambda _: ())
    host.prompt.reset_mock()
    adopt = invoke("adopt", "--pr", "107", "--title", "Duplicate", "--preview", code=1)
    assert "already has a delivery" in adopt
    assert "Existing run" in invoke("feedback", "--pr", "107", "--preview")
    text = invoke(*REVIEW)
    assert "resume --pr 107" in text and "--request" not in text
    assert "Finish or resume" in invoke(*REVIEW, "--request", code=1)
    assert "Finish or resume" in invoke(*MERGE, "--preview", code=1)
    assert not site.requests
    host.prompt.assert_not_called()

    assert "Ready for review" in invoke("resume", "--pr", "107")
    assert host.saved().id == pending.id and host.saved().phase == "published"
    assert host.mutations == ["createPullRequest"]


def test_parked_follow_up_is_not_a_changed_pr(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    fake_writer(site.host.root, monkeypatch, "exit 0\n")
    invoke("resume", "--pr", "107", "--work", "Add another case")
    pending = site.host.saved()
    assert pending.id != run.id and pending.phase == "parked"
    assert pending.publication.confirmed and site.head == run.head
    text = invoke(*REVIEW)
    assert "resume --pr 107" in text and "changed since delivery" not in text
    assert "--request" not in text and len(site.requests) == 1


def test_replacement_pr_cannot_reuse_the_original_delivery(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    host = site.host
    original = records.saved_budget(run)
    host.prompt.reset_mock()
    # Keep the URL, branch, and commit identical. Only the PR identity changes.
    host.pull["id"] = "replacement"
    site.comments.clear()
    view = json.loads(invoke(*REVIEW, "--json"))
    assert not view["required"] and not view["actions"] and not view["missing"]
    text = invoke(*REVIEW)
    assert "No linked delivery" in text and "0/0" not in text
    assert "confirmed delivery" in invoke(*REVIEW, "--request", code=1)
    assert "No linked delivery" in invoke(*MERGE, "--preview", code=1)
    for args in ((), ("--json",), ("--work", "Add another case")):
        error = invoke("resume", "--pr", "107", *args, code=1)
        assert "different PR" in error and "rounds left" not in error
    assert "Existing PR #107" in invoke("adopt", "42", "--pr", "107", "--preview")
    assert host.saved().id == run.id and len(site.requests) == 1
    host.prompt.assert_not_called()
    assert records.saved_budget(run) == original
    offline = json.loads(invoke("resume", "--pr", "107", "--offline", "--json"))
    assert offline["id"] == run.id and offline["pr_review"]["heads"] == [run.head]


def test_review_without_a_pr_id_cannot_supply_or_spend_a_live_allowance(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = ReviewChoice(runner="github", reviewers=("pat",), max_rounds=1)
    old = records.pr_budget(PR, previous, spend_on="old")
    assert old.node_id is None
    run = deliver(site, monkeypatch)
    assert records.pr_budget(PR, None) == old
    current = records.saved_budget(run)
    assert current and current.node_id == site.host.pull["id"]
    assert current.heads == (run.head,) and current.bots == ("codex",)
    assert len(site.requests) == 1


def test_external_push_withholds_review_request_but_keeps_history(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    host = site.host
    teammate = host.root.parent / "teammate"
    git(
        host.root,
        "clone",
        "-b",
        run.destination_branch,
        str(host.root.parent / "origin.git"),
        str(teammate),
    )
    git(
        teammate,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "Teammate update",
    )
    git(teammate, "push", "origin", "HEAD")
    view = json.loads(invoke(*REVIEW, "--json"))
    assert view["head"] != run.head and view["rounds"] == 1 and view["required"]
    assert not view["actions"] and view["missing"] == ["codex"]
    text = invoke(*REVIEW)
    assert "--request" not in text and "changed since delivery" in text
    assert "confirmed delivery" in invoke(*REVIEW, "--request", code=1)
    assert len(site.requests) == 1


def test_external_merge_keeps_checkpoint_and_dirty_files(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    host = site.host
    test_delivery_status.merge(host)
    host.prompt.reset_mock()
    (run.checkout / "untracked").touch()
    assert "preserved" in invoke(*MERGE, "--cleanup")
    assert (run.checkout / "untracked").exists()
    (run.checkout / "untracked").unlink()
    with monkeypatch.context() as context:
        context.chdir(run.checkout)
        invoke("park", "--next", "Inspect an idea")
    assert "checkpoint" in invoke(*MERGE, "--cleanup")
    assert run.checkout.exists() and "state: closed" not in (run.root / "ISSUES.md").read_text()
    host.prompt.assert_not_called()


def _correct_feedback(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> str:
    host = site.host
    site.codex(site.head, clean=False)
    discussions = test_feedback.Conversations(host)

    def dispatch(args: list[str], *, input_text: str, timeout: int) -> Mock:
        query = json.loads(input_text)["query"]
        endpoint = (
            discussions.request
            if (
                ("reviewThreads(" in query and "mergeStateStatus" not in query)
                or "PullRequestReviewThread" in query
                or "resolveReviewThread(" in query
            )
            else site
        )
        return endpoint(args, input_text=input_text, timeout=timeout)

    monkeypatch.setattr(github, "run", dispatch)
    fake_writer(
        host.root,
        monkeypatch,
        f"echo correction > fix.py\n{SUBMIT} --fixed '1=tested' > ../answer\n",
    )
    host.prompt.reset_mock()
    out = invoke("feedback", "--pr", "107")
    assert "Ready for review" in out and discussions.writes == ["T1"]
    return out


@pytest.mark.parametrize("opt_out", [False, True])
def test_feedback_asks_again_for_automatic_closure_unless_deselected(
    site: GitHub, monkeypatch: pytest.MonkeyPatch, opt_out: bool
) -> None:
    host = site.host
    config = CONFIG.replace(
        "provider: {name: markdown}",
        "provider: {name: markdown, status_rules: {merged: {mode: automatic}}}",
    )
    change_base(host, ".wade.yml", config)
    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first\n")
    if opt_out:
        monkeypatch.setattr(prompts, "is_tty", lambda: True)
        monkeypatch.setattr(prompts, "select", lambda *_: 0)
        monkeypatch.setattr(prompts, "multi_select", lambda *_: [])
    invoke("implement", "42", *(["--edit"] if opt_out else []))
    first = host.saved()
    assert bool(first.status_actions) is not opt_out
    _correct_feedback(site, monkeypatch)
    corrected = host.saved()
    assert corrected.id != first.id and corrected.head != first.head
    host.prompt.assert_called_once()
    move = "after full merge into integration"
    assert (move in host.prompt.call_args.args[0]) is not opt_out
    assert (move in host.prompt.call_args.args[2]) is not opt_out
    assert "state: closed" not in (host.root / "ISSUES.md").read_text()
    site.codex(site.head)
    assert "Merged" in invoke(*MERGE)
    task, other = (host.root / "ISSUES.md").read_text().split("## #43")
    assert ("state: closed" in task) is not opt_out
    assert "state: open" in other


@pytest.mark.parametrize("limit", [1, 2])
def test_feedback_rerequests_only_with_fresh_authority_and_room(
    site: GitHub, monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    host = site.host
    first = deliver(site, monkeypatch, reviewers=f"bots: [codex], max_rounds: {limit}")
    old = site.head
    out = _correct_feedback(site, monkeypatch)
    reply = json.loads(invoke("resume", "--pr", "107", "--json"))["reply"]["message"]
    assert "rounds left" not in reply
    assert first.head == old and site.head != old
    assert len(site.requests) == limit and host.prompt.call_count == limit
    assert len(records.pr_budget(PR, None).heads) == limit
    if limit == 1:
        assert "No rounds left" in out
        host.prompt.return_value = False
        assert "declined" in invoke(*REVIEW, "--request")
        assert "Add one review round" in host.prompt.call_args.args[0]
        assert len(site.requests) == 1 and records.pr_budget(PR, None).limit == 1
        host.prompt.return_value = True
        assert "Requested codex" in invoke(*REVIEW, "--request")
    assert records.pr_budget(PR, None).heads == (old, site.head)
    assert len(site.requests) == 2
    assert "review the latest commit" in invoke(*MERGE, code=1)
    site.codex(site.head)
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert len(json.loads(invoke(*REVIEW, "--json"))["reviews"]) == 2


def test_delivery_status_and_today_show_missing_review_offline(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    deliver(site, monkeypatch)
    assert "Waiting for review from codex" in invoke("status")
    before = invoke("today", "--offline")
    assert "Waiting for review from codex" in before
    site.codex(site.head)
    host.pull["comments"] = {"nodes": site.comments}
    assert "Waiting for review from codex" not in invoke("status")
    assert "Waiting for review from codex" not in invoke("today", "--offline")
    replay = json.loads(invoke("resume", "--pr", "107", "--json"))["reply"]
    assert "pending" not in replay["message"].lower()
    assert "GitHub review status" in replay["message"] and "--repo" in replay["message"]
    assert "--request" not in replay["message"]
    monkeypatch.chdir(host.saved().checkout)
    assert json.loads(invoke("submit", "--json")) == replay
    assert len(site.requests) == 1


@pytest.mark.parametrize("who", ["absent", "me", "wrong/team", "invisible"])
def test_required_reviewer_can_be_corrected_for_one_run(
    site: GitHub, who: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    settings = CONFIG.replace("project:\n", "project:\n  required_reviews: [pr_review]\n")
    settings += f"\nrecipes:\n  defaults:\n    pr_review: {{reviewers: [{who}]}}\n"
    change_base(host, ".wade.yml", settings)
    replacement = Mock(side_effect=["pat"])
    monkeypatch.setattr(prompts, "input_prompt", replacement)
    assert f"Cannot verify {who}" in invoke("implement", "42", "--recipe", "pr-only", "--preview")
    assert not records.history(host.root / ".git") and not site.requests
    host.prompt.assert_not_called()
    replacement.assert_not_called()

    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first\n")
    invoke("implement", "42", "--recipe", "pr-only")
    assert host.saved().preview.recipe.pr_review.reviewers == ("pat",)
    [request] = site.requests
    assert request["userLogins"] == ["pat"] and not request["teamSlugs"]
    assert (host.root / ".wade.yml").read_text() == settings


def test_skipped_unavailable_name_preserves_the_required_review(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prompts, "input_prompt", lambda *args, **kwargs: "")
    run = deliver(site, monkeypatch, reviewers="reviewers: [absent]")
    assert not site.requests and run.head
    assert json.loads(invoke(*REVIEW, "--json"))["missing"] == ["a human reviewer"]
    site.review("pat", run.head)
    assert not json.loads(invoke(*REVIEW, "--json"))["missing"]


def test_approval_rechecks_merge_and_request_and_rejects_unconfirmed_result(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    run = deliver(site, monkeypatch, required=False, quick=True)

    def changed(*args: str) -> bool:
        host.pull["isDraft"] = True
        return True

    host.prompt.side_effect = changed
    assert "No additional" in invoke(*REVIEW, "--request")
    assert not site.requests
    host.pull["isDraft"] = False

    def late_failure(*args: str) -> bool:
        site.ci = "FAILURE"
        return True

    host.prompt.side_effect = late_failure
    assert "changed" in invoke(*MERGE, code=1)
    assert not site.requests
    site.ci = "SUCCESS"
    host.prompt.side_effect = None
    site.real_merge = False
    assert "Cannot verify" in invoke(*MERGE, "--cleanup", code=1)
    assert run.checkout.exists() and "state: closed" not in (host.root / "ISSUES.md").read_text()
    assert len(site.requests) == 1


def test_changed_target_unapproved_issue_link_and_current_changes_request_block_merge(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    deliver(site, monkeypatch)
    site.codex(site.head)
    host.prompt.reset_mock()
    host.pull["baseRefName"] = "trunk"
    assert "confirmed delivery" in invoke(*MERGE, code=1)
    host.pull["baseRefName"] = "integration"
    before = str(host.pull["body"])
    host.pull["body"] = before + "\nFixes #49"
    host.prompt.return_value = False
    assert "declined" in invoke(*MERGE)
    assert "example/test#49" in host.prompt.call_args.args[0]
    host.prompt.reset_mock()
    host.prompt.return_value = True
    host.pull["body"] = before
    site.review("pat", site.head, "CHANGES_REQUESTED")
    assert "requested changes" in invoke(*MERGE, code=1)
    host.prompt.assert_not_called()
    assert len(site.requests) == 1


def test_no_approval_from_piped_stdin(site: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(site, monkeypatch, required=False, quick=True)
    monkeypatch.setattr(approval, "confirm_action", REAL_CONFIRM)
    monkeypatch.setattr(approval, "can_confirm", REAL_CAN_CONFIRM)
    for args in ((*REVIEW, "--request"), MERGE):
        result = CliRunner().invoke(app, list(args), input="y\ny\n")
        assert result.exit_code == 1 and "WADE_DECISION" in result.output
    assert not site.requests


def test_edited_ignored_file_during_confirmation_prevents_removal(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.merge(site.host)
    with (run.common / "info/exclude").open("a") as stream:
        stream.write("\n.env.local\n")
    local = run.checkout / ".env.local"
    local.write_text("old")

    def edit(*args: str) -> bool:
        local.write_text("new")
        return True

    site.host.prompt.side_effect = edit
    assert "preserved" in invoke(*MERGE, "--cleanup")
    assert local.read_text() == "new"


@pytest.mark.parametrize("during", [False, True])
def test_cleanup_rechecks_ignored_content_between_conversation_answers(
    site: GitHub, monkeypatch: pytest.MonkeyPatch, during: bool
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.merge(site.host)
    with (run.common / "info/exclude").open("a") as stream:
        stream.write("\n.env.local\n")
    local = run.checkout / ".env.local"
    local.write_text("old")
    monkeypatch.setattr(approval, "confirm_action", REAL_CONFIRM)
    monkeypatch.setattr(approval, "can_confirm", REAL_CAN_CONFIRM)
    command = (*MERGE, "--cleanup")
    first = invoke(*command).split("WADE_DECISION=")[1].split()[0]
    if during:

        def approve(*args: str) -> bool:
            result = REAL_CONFIRM(*args)
            local.write_text("new")
            return result

        monkeypatch.setattr(approval, "confirm_action", approve)
    else:
        local.write_text("new")
    monkeypatch.setenv("WADE_DECISION", first)
    updated = invoke(*command)
    assert "WADE_DECISION=" in updated and first not in updated
    assert local.read_text() == "new"
    if during:
        assert "Ignored files changed" in updated
    monkeypatch.setattr(approval, "confirm_action", REAL_CONFIRM)
    monkeypatch.setenv("WADE_DECISION", updated.split("WADE_DECISION=")[1].split()[0])
    assert "Removed the clean checkout" in invoke(*command)


def test_new_ignored_file_in_existing_directory_prevents_removal(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.merge(site.host)
    with (run.common / "info/exclude").open("a") as stream:
        stream.write("\nscratch/\n")
    scratch = run.checkout / "scratch"
    scratch.mkdir()
    (scratch / "old.txt").touch()

    def another_file(*args: str) -> bool:
        (scratch / "new.txt").write_text("keep me")
        return True

    site.host.prompt.side_effect = another_file
    message = invoke(*MERGE, "--cleanup")
    assert "preserved" in message
    assert (scratch / "new.txt").read_text() == "keep me"


def test_worktree_custom_identifier_is_an_exact_alias(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    run.preview = run.preview.model_copy(update={"custom_id": "PAY-142"})
    records.save(run)
    assert invoke("cd", "PAY-142").strip() == invoke("cd", "42").strip() == str(run.checkout)
    assert "Select one checkout" in invoke("cd", "pay-142", code=1)


def test_cleanup_rechecks_local_files_after_the_last_github_read(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    test_delivery_status.merge(site.host)
    with (run.common / "info/exclude").open("a") as stream:
        stream.write("\n.env.local\n")
    late = run.checkout / ".env.local"
    inspect = published.inspect

    def finish_read(key: PullRequestKey) -> PullHealth:
        result = inspect(key)
        late.write_text("unsaved note")
        return result

    def approve(*args: str) -> bool:
        monkeypatch.setattr(published, "inspect", finish_read)
        return True

    site.host.prompt.side_effect = approve
    message = invoke(*MERGE, "--cleanup")
    assert late.read_text() == "unsaved note"
    assert "preserved" in message


def test_cleanup_includes_ignored_paths_and_preserves_later_files(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch)
    host = site.host
    test_delivery_status.merge(host)
    exclude = run.common / "info/exclude"
    with exclude.open("a") as stream:
        stream.write("\n.env.*\n")
    (run.checkout / ".env.local").write_text("private note")
    host.prompt.return_value = False
    assert "Kept the local checkout" in invoke(*MERGE, "--cleanup")
    question = host.prompt.call_args.args[0]
    assert ".env.local" in question and "private note" not in question

    def add_file(*args: str) -> bool:
        (run.checkout / ".env.new").touch()
        return True

    host.prompt.side_effect = add_file
    assert "preserved" in invoke(*MERGE, "--cleanup")
    assert (run.checkout / ".env.local").read_text() == "private note"
    assert (run.checkout / ".env.new").exists()


def test_only_send_remaining_approved_reviewers_if_one_is_added_during_confirmation(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch, reviewers="reviewers: [pat, bob]", required=False, quick=True)

    def external_request(*args: str) -> bool:
        site.pending.append({"requestedReviewer": {"login": "pat"}})
        return True

    site.host.prompt.side_effect = external_request
    assert "Requested bob" in invoke(*REVIEW, "--request")
    assert [op["userLogins"] for op in site.requests] == [["bob"]]
    site.pending.clear()
    site.review("bob", site.head, "COMMENTED")
    status = json.loads(invoke(*REVIEW, "--json"))
    assert "bob" in status["missing"]
    assert not any("bob request unconfirmed" in note for note in status["notes"])
    assert records.pr_budget(PR, None).heads == (site.head,)


def test_partial_optional_feedback_disclosed_before_merge(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch, required=False, quick=True)
    site.truncated = True
    site.host.prompt.return_value = False
    assert "declined" in invoke(*MERGE)
    assert "partial" in site.host.prompt.call_args.args[0].lower()
    assert not site.requests


def test_merge_rechecks_live_base_requirements_before_authorizing(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(site, monkeypatch, required=False, quick=True)
    host = site.host
    host.prompt.reset_mock()
    settings = (host.root / ".wade.yml").read_text()
    change_base(
        host,
        ".wade.yml",
        settings.replace("project:\n", "project:\n  required_reviews: [pr_review]\n"),
    )
    assert "requires pr_review" in invoke(*MERGE, "--preview", code=1)
    host.prompt.assert_not_called()
    assert not site.requests


def test_unconfirmed_merge_reports_the_failure_without_repeating_or_cleaning_up(
    site: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = deliver(site, monkeypatch, required=False, quick=True)
    site.real_merge = False
    site.drop = "mergePullRequest"
    message = invoke(*MERGE, "--cleanup", code=1)
    assert "Cannot confirm the GitHub result" in message and "Cannot verify" in message
    assert len(site.requests) == 1
    assert run.checkout.exists()

"""Prove the plan → tracker → draft → reviewed delivery path with real local Git."""

from __future__ import annotations

import json
import re
import subprocess
from unittest.mock import Mock

import pytest

from tests.integration import test_delivery
from tests.integration.delivery_project import PR, fake_writer, git
from tests.integration.test_delivery import SUBMIT, Host, invoke
from tests.integration.test_planning import PLAN, file, saved
from wade.config.loader import ConfigError
from wade.models.activity import Exclusions
from wade.models.config import ProviderConfig, ProviderID
from wade.models.task import Task, parse_dependency_refs
from wade.providers import delivery as github
from wade.providers import github as issues
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import delivery_preview, project_setup
from wade.services.delivery import records
from wade.utils.http import HTTPClient

host = test_delivery.host


def split(host: Host, *, issue: bool = True, content: str = PLAN) -> tuple[str, ...]:
    files = (
        file(
            host,
            content.replace("medium", "complex")
            + "\n## Depends On\n- PLAN-copy.md\n\n## Base Branch\nintegration\n",
            "PLAN-migrate.md",
        ),
        file(
            host,
            content.replace("Bound retries", "Explain retries").replace("medium", "easy")
            + "\n## Base Branch\nintegration\n",
            "PLAN-copy.md",
        ),
    )
    source = ("--issue", "42") if issue else ("Improve retries",)
    assert "reviewed" in invoke(
        "plan", *source, "--base", "trunk", "--from", files[0], "--from", files[1]
    )
    return ("plan", "--resume", saved(host).id, "--publish")


def tracker(host: Host) -> MarkdownIssueProvider:
    return MarkdownIssueProvider(ProviderConfig(name=ProviderID.MARKDOWN), project_root=host.root)


def preview(task: str) -> dict:
    return json.loads(invoke("implement", task, "--preview", "--json"))


def test_split_creates_linked_children_on_their_own_base_once(host: Host) -> None:
    command = split(host)
    path = host.root / "ISSUES.md"
    original = path.read_bytes()
    for flag in ("--preview", "--json"):
        message = invoke(*command, flag)
        assert "quick-fix" in message and "rigorous" in message
        assert "integration" in message and "trunk" in message
        assert path.read_bytes() == original
    host.prompt.return_value = False
    assert "declined" in invoke(*command)
    assert path.read_bytes() == original and not saved(host).publication
    host.prompt.return_value = True
    host.prompt.reset_mock()
    assert "Published" in invoke(*command)
    assert path.read_bytes().startswith(original)
    store = tracker(host)
    items = {t.title: t for t in store.list_tasks() if t.parent_id == "42"}
    copy, migrate = items["Explain retries"], items["Bound retries"]
    assert copy.complexity == "easy" and migrate.complexity == "complex"
    assert parse_dependency_refs(migrate.body, "markdown")["depends_on"] == [copy.id]
    assert "PLAN-copy.md" not in migrate.body
    for child, expected in ((copy, "quick-fix"), (migrate, "rigorous")):
        data = preview(child.id)
        assert data["target"]["base"] == "integration"
        assert data["target"]["reason"] == "accepted plan"
        assert data["recipe"]["name"] == expected and data["recipe"]["planning"] == "reuse"
        assert data["plan"]["task"]["task_id"] == child.id
        assert not data.get("scaffold")
    host.expected_branch = "wade/" + migrate.id
    assert "still open" in str(preview(migrate.id)["warnings"])
    assert not records.history(host.root / ".git")
    parent = preview("42")
    assert parent["target"]["base"] == "trunk" and parent["plan"] is None
    assert parent["task"]["has_open_children"]
    complete = path.read_bytes()
    assert "Published" in invoke(*command)
    assert path.read_bytes() == complete and not host.mutations
    host.prompt.assert_called_once()
    host.review.assert_called_once()
    store.close_task(copy.id)
    store.close_task(migrate.id)
    assert not store.read_task("42").keep_open
    assert preview("42")["target"]["base"] == "trunk"


def test_retry_keeps_refreshed_requirements_on_created_child(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(host, "spec.md", "original requirement")
    command = split(host, content=PLAN.replace("Add a cap", "PRD: spec.md\n\nAdd a cap"))
    original = MarkdownIssueProvider.create_planned

    def interrupt(self: MarkdownIssueProvider, *args: object, **kwargs: object) -> Task:
        if "Bound retries" in str(args):
            raise OSError("interrupted")
        return original(self, *args, **kwargs)

    with monkeypatch.context() as changed:
        changed.setattr(MarkdownIssueProvider, "create_planned", interrupt)
        assert "Resume" in invoke(*command, code=1)
    previous = saved(host).accepted["PLAN-copy.md"]
    test_delivery.change_base(host, "spec.md", "updated requirement")
    assert "Published" in invoke(*command)
    current = saved(host).accepted["PLAN-copy.md"]
    assert current.requirements[0].content == "updated requirement"
    assert current.scope_digest != previous.scope_digest and not current.reviewed


def test_lost_task_create_result_recovers_without_a_duplicate(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = split(host, issue=False)
    original = MarkdownIssueProvider.create_planned
    created = []

    def lose_reply(self: MarkdownIssueProvider, *args: object, **kwargs: object) -> Task:
        result = original(self, *args, **kwargs)
        created.append(result.id)
        if len(created) == 1:
            raise OSError("lost response")
        return result

    monkeypatch.setattr(MarkdownIssueProvider, "create_planned", lose_reply)
    host.prompt.reset_mock()
    assert saved(host).id in invoke(*command, code=1)
    assert len(created) == 1
    assert "Published" in invoke(*command)
    assert len(created) == 2 and len(tracker(host).list_tasks()) == 4
    assert (
        parse_dependency_refs(tracker(host).read_task(created[1]).body, "markdown")["depends_on"]
        == created[:1]
    )
    host.prompt.assert_called_once()


def test_edited_estimate_is_reviewed_before_publication(host: Host) -> None:
    command = split(host)
    update = (*command, "--estimate", "PLAN-copy.md=medium")
    assert "feature" in invoke(*update, "--preview")
    assert host.review.call_count == 1
    assert "Published" in invoke(*update)
    assert "Published" in invoke(*update)
    assert host.review.call_count == 2
    member = next(t for t in tracker(host).list_tasks() if t.title == "Explain retries")
    assert member.complexity == "medium" and preview(member.id)["recipe"]["name"] == "feature"
    assert "published" in invoke("plan", "--resume", saved(host).id, "--from", file(host), code=1)
    assert "Published" in invoke(*command)
    assert len(tracker(host).list_tasks()) == 4


def test_existing_issue_gets_one_draft_then_the_writer_updates_that_pr(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke("plan", "--issue", "42", "--from", file(host))
    command = ("plan", "--resume", saved(host).id, "--publish", "--drafts")
    repo = host.root
    before = git(repo, "status", "--porcelain")
    host.drop = "createPullRequest"
    assert "resume" in invoke(*command, code=1)
    assert host.pull["isDraft"] and host.mutations == ["createPullRequest"]
    assert "Published" in invoke(*command)
    assert "Bound retries" in str(host.pull["body"])
    assert not records.history(repo / ".git")
    assert len(tracker(host).list_tasks()) == 2 and git(repo, "status", "--porcelain") == before
    assert not git(repo, "branch", "--list", "wade/42")
    start = git(repo, "ls-remote", "origin", "refs/heads/wade/42").split()[0]
    assert git(repo, "rev-parse", start + "^") == saved(host).target.revision
    assert not git(repo, "diff", start + "^", start)
    assert "#107" in invoke("implement", "42", "--preview")
    assert "not both" in invoke("resume", "43", "--pr", "107", code=1)
    with monkeypatch.context() as offline:
        remote = Mock(side_effect=AssertionError("offline resume contacted the remote"))
        offline.setattr("wade.services.delivery_preview.resolve_target", remote)
        assert "without --offline" in invoke("resume", "--pr", "107", "--offline", code=1)
        remote.assert_not_called()
    assert "wade implement -- 42" in invoke("resume", "--pr", "107")
    parked = json.loads(invoke("resume", "--pr", "107", "--json"))
    assert parked["phase"] == "planned" and parked["task"]["task_id"] == "42"
    assert not records.history(repo / ".git")
    host.pull["body"] = (
        str(host.pull["body"]) + "\n\n## Operator notes\nCheck the dashboard first.\n"
    )
    fake_writer(repo, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../result\n")
    assert "Ready for review" in invoke("implement", "42")
    run = host.saved()
    assert run.start == start and run.pr == PR
    assert host.mutations == [
        "createPullRequest",
        "updatePullRequest",
        "markPullRequestReadyForReview",
    ]
    assert not host.pull["isDraft"] and "Bound retries" in str(host.pull["body"])
    assert "Check the dashboard first." in str(host.pull["body"])
    assert git(run.checkout, "rev-parse", "HEAD^") == start
    assert "Published" in invoke(*command)
    assert len(host.mutations) == 3


def smaller_pair(host: Host) -> tuple[str, ...]:
    return (
        "--from",
        file(
            host,
            PLAN.replace("Bound retries", "Explain retries").replace("medium", "easy"),
            "PLAN-copy.md",
        ),
        "--from",
        file(
            host,
            PLAN.replace("medium", "complex") + "\n## Depends On\n- PLAN-copy.md\n",
            "PLAN-migrate.md",
        ),
    )


def test_github_native_children_use_qualified_recovery_and_one_write_per_issue(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(
        host, ".wade.yml", test_delivery.CONFIG.replace("name: markdown", "name: github")
    )
    prefix = "https://github.com/example/test/issues/"
    tasks = {
        "42": {
            "number": 42,
            "title": "Original parent",
            "body": "Keep this brief.",
            "html_url": prefix + "42",
        }
    }
    paginated = []

    def response(data: object) -> Mock:
        return Mock(returncode=0, stdout=json.dumps(data))

    def rest(args: list[str], **kwargs: object) -> Mock:
        assert args[:4] == ["gh", "api", "--hostname", "github.com"]
        if "--paginate" in args:
            assert args[4:] == [
                "--paginate",
                "--slurp",
                "repos/example/test/issues?state=all&per_page=100",
            ]
            paginated.append(True)
            return response([list(tasks.values())])
        assert args[4].startswith("repos/example/test/issues/")
        return response(tasks[args[4].split("/")[-1]])

    def graphql(args: list[str], *, input_text: str, timeout: int) -> Mock:
        request = json.loads(input_text)
        query, variables = request["query"], request["variables"]
        if "hasIssuesEnabled" in query:
            return response(
                {
                    "data": {
                        "repository": {
                            "nameWithOwner": "example/test",
                            "id": "repo",
                            "hasIssuesEnabled": True,
                        }
                    }
                }
            )
        if "createIssue(" in query:
            item = variables["input"]
            assert item["repositoryId"] == "repo" and item["parentIssueId"] == "node-42"
            number = 40 + 2 + len(tasks)
            tasks[str(number)] = {
                "number": number,
                "title": item["title"],
                "body": item["body"],
                "html_url": prefix + str(number),
            }
            if len(tasks) == 2:
                raise subprocess.TimeoutExpired(args, timeout)
            return response({"data": {"createIssue": {"issue": {"number": number}}}})
        if match := re.search(r"issue\(number:(\d+)\)", query):
            assert variables == {"name": "test", "owner": "example"}
            number_text = match[1]
            return response(
                {
                    "data": {
                        "repository": {
                            "nameWithOwner": "example/test",
                            "issue": {
                                "id": "node-" + number_text,
                                "url": prefix + number_text,
                                "parent": None
                                if number_text == "42"
                                else {"number": 42, "url": prefix + "42"},
                            },
                        }
                    }
                }
            )
        return host.request(args, input_text=input_text, timeout=timeout)

    monkeypatch.setattr(issues, "run", rest)
    monkeypatch.setattr(github, "run", graphql)
    assert "reviewed" in invoke("plan", "--issue", "42", *smaller_pair(host))
    command = ("plan", "--resume", saved(host).id, "--publish")
    assert "Resume" in invoke(*command, code=1)
    assert len(tasks) == 2 and not paginated
    assert "Published" in invoke(*command)
    assert paginated == [True] and len(tasks) == 3
    assert preview("43")["recipe"]["name"] == "quick-fix"
    assert preview("44")["recipe"]["name"] == "rigorous"
    assert "**Depends on:** #43" in tasks["44"]["body"]
    assert tasks["42"]["body"] == "Keep this brief." and not host.mutations


def test_clickup_children_use_exact_ids_list_and_alias_after_a_dropped_reply(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery.change_base(
        host,
        ".wade.yml",
        test_delivery.CONFIG.replace(
            "name: markdown", "name: clickup, settings: {team_id: team, list_id: checkout}"
        ),
    )
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fixture")
    parent = {
        "id": "a0",
        "team_id": "team",
        "list": {"id": "checkout"},
        "name": "Parent",
        "status": {"status": "open", "type": "open"},
    }
    rows = {"a0": parent}
    ids = iter(["001Ab/z", "bc"])
    lookups = []

    def get(client: HTTPClient, path: str, params: dict | None = None, **kwargs: object) -> dict:
        if path == "/api/v2/team/team/task":
            assert params["include_closed"] == "true" and params["subtasks"] == "true"
            assert params["list_ids[]"] == "checkout"
            lookups.append(True)
            return {"tasks": list(rows.values())}
        assert params["include_markdown_description"] == "true"
        key = {"001Ab%2Fz": "001Ab/z", "PAY-142": "001Ab/z"}.get(
            path.split("/")[-1], path.split("/")[-1]
        )
        return rows[key]

    def post(client: HTTPClient, path: str, json: dict) -> dict:
        assert path == "/api/v2/list/checkout/task" and json["parent"] == "a0"
        identity = next(ids)
        rows[identity] = {
            **parent,
            "id": identity,
            "custom_id": "PAY-142" if identity != "bc" else "PAY-143",
            "name": json["name"],
            "markdown_description": json["markdown_content"],
            "tags": [{"name": tag} for tag in json["tags"]],
            "parent": json["parent"],
        }
        if identity == "001Ab/z":
            raise OSError("dropped reply")
        return rows[identity]

    monkeypatch.setattr(HTTPClient, "get", get)
    monkeypatch.setattr(HTTPClient, "post", post)
    assert "reviewed" in invoke("plan", "--issue", "a0", *smaller_pair(host))
    command = ("plan", "--resume", saved(host).id, "--publish")
    assert "Resume" in invoke(*command, code=1)
    parent["list"] = {"id": "another"}
    assert "different ClickUp list" in invoke(*command, code=1)
    assert len(rows) == 2 and not lookups
    parent["list"] = {"id": "checkout"}
    assert "Published" in invoke(*command)
    assert len(rows) == 3 and lookups == [True]
    for task_id in ("001Ab/z", "PAY-142"):
        proposal = preview(task_id)
        assert (
            proposal["key"]["task_id"] == "001Ab/z" and proposal["plan"]["task"] == proposal["key"]
        )
        assert proposal["recipe"]["name"] == "quick-fix"
    migration = preview("bc")
    assert migration["recipe"]["name"] == "rigorous"
    assert parse_dependency_refs(migration["task"]["body"], "clickup")["depends_on"] == ["001Ab/z"]
    assert parent["status"]["type"] == "open" and not host.mutations


@pytest.mark.parametrize("change", ["parent", "base", "tracker"])
def test_publication_rechecks_the_approved_targets_before_first_creation(
    host: Host, change: str
) -> None:
    command = split(host)
    store = tracker(host)

    def approve(*args: object) -> bool:
        if change == "parent":
            store.update_task("42", body="New requirements.")
        elif change == "base":
            test_delivery.change_base(host, "more.txt", "Another PR merged.")
        else:
            test_delivery.change_base(
                host,
                ".wade.yml",
                test_delivery.CONFIG.replace(
                    "name: markdown", "name: markdown, settings: {path: OTHER.md}"
                ),
            )
        return True

    host.prompt.side_effect = approve
    assert "Resume" in invoke(*command, code=1)
    assert len(store.list_tasks()) == 2 and not (host.root / "OTHER.md").exists()
    assert not saved(host).publication and not host.mutations


def test_implementation_requires_the_original_planning_draft(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "Published" in invoke("plan", "--issue", "42", "--from", file(host), "--drafts")
    host.prompt.reset_mock()
    # Each failed preview leaves the same draft available for the next read.
    for field, value in (
        ("baseRefName", "trunk"),
        ("body", "Changed plan"),
        ("isDraft", False),
        ("id", "new"),
        ("state", "CLOSED"),
    ):
        with monkeypatch.context() as patch:
            patch.setitem(host.pull, field, value)
            output = invoke("implement", "42", code=1)
            assert "draft" in output or "GitHub returned" in output, field
            host.prompt.assert_not_called()
            assert not records.history(host.root / ".git"), field

    def change_draft(*args: object) -> bool:
        host.pull["isDraft"] = False
        return True

    host.prompt.side_effect = change_draft
    output = invoke("implement", "42", code=1)
    assert "The PR changed head, destination or state" in output
    host.prompt.assert_called_once()
    assert not records.history(host.root / ".git")
    assert host.mutations == ["createPullRequest"]


def test_implementation_rejects_a_new_commit_on_the_planning_draft(host: Host) -> None:
    assert "Published" in invoke("plan", "--issue", "42", "--from", file(host), "--drafts")
    host.prompt.reset_mock()
    repo = host.root
    git(repo, "fetch", "origin", "wade/42")
    new = git(repo, "commit-tree", "FETCH_HEAD^{tree}", "-p", "FETCH_HEAD", "-m", "Someone else")
    git(repo, "push", "origin", new + ":refs/heads/wade/42")
    output = invoke("implement", "42", code=1)
    assert "draft" in output or "GitHub returned" in output
    assert not records.history(host.root / ".git")
    host.prompt.assert_not_called()
    assert host.mutations == ["createPullRequest"]


@pytest.mark.parametrize(("count", "base_change"), [(1, False), (2, False), (2, True)])
def test_preapproved_publication_is_bounded_by_tasks_branches_and_drafts(
    host: Host, count: int, base_change: bool
) -> None:
    host.prompt.side_effect = [True, False]
    members = smaller_pair(host)
    if base_change:
        file(host, PLAN + "\n## Base Branch\ntrunk\n", "PLAN-copy.md")
    output = invoke("plan", "Make it clear", *members, "--publish-up-to", str(count))
    assert "up to" in host.prompt.call_args_list[0].args[0]
    assert "ISSUES.md" in host.prompt.call_args_list[0].args[0]
    if count == 1 or base_change:
        assert "declined" in output and len(tracker(host).list_tasks()) == 2
        assert host.prompt.call_count == 2
    else:
        assert "Published" in output and len(tracker(host).list_tasks()) == 4
        host.prompt.assert_called_once()
    assert not host.mutations
    host.review.assert_called_once()


def test_cannot_publish_from_a_rejected_or_replaced_proposal(host: Host) -> None:
    from tests.integration.test_planning import BLOCK

    host.review.return_value = test_delivery.response(BLOCK)
    assert "Specify rollback" in invoke("plan", "Try", "--from", file(host), "--publish")
    assert not saved(host).publication and len(tracker(host).list_tasks()) == 2
    host.prompt.assert_called_once()


def test_cannot_publish_an_unrelated_task_when_the_reply_is_uncertain(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = split(host)
    real = MarkdownIssueProvider.create_planned

    def lost(self: MarkdownIssueProvider, *args: object, **kwargs: object) -> Task:
        item = real(self, *args, **kwargs)
        self.update_task(item.id, body=item.body + "\nChanged by a teammate.")
        raise OSError("lost response")

    monkeypatch.setattr(MarkdownIssueProvider, "create_planned", lost)
    assert "Resume" in invoke(*command, code=1)
    assert "Check the title" in invoke(*command, code=1)
    assert "Check the title" in invoke(*command, code=1)
    assert len(tracker(host).list_tasks()) == 3
    assert not saved(host).accepted and not host.mutations


def test_replanning_a_task_keeps_its_empty_draft_and_promotes_the_current_plan(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "Published" in invoke("plan", "--issue", "42", "--from", file(host), "--drafts")
    host.pull["body"] = str(host.pull["body"]) + "\n\n## Related work\nKeep my notes."
    updated = file(host, PLAN + "\n## Rollout\nCheck error rates.\n")
    assert "reviewed" in invoke("plan", "--issue", "42", "--from", updated)
    assert "#107" in invoke("implement", "42", "--preview")
    assert "Check error rates." not in str(host.pull["body"])
    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../result\n")
    assert "Ready for review" in invoke("implement", "42")
    assert host.mutations == [
        "createPullRequest",
        "updatePullRequest",
        "markPullRequestReadyForReview",
    ]
    assert "Keep my notes." in str(host.pull["body"])
    assert str(host.pull["body"]).count("Check error rates.") == 1


def test_preapproval_preview_and_crlf_plans(host: Host) -> None:
    out = invoke("plan", "Add the cap", "--publish-up-to", "2", "--drafts", "--preview")
    assert "up to 2" in out and "ISSUES.md" in out and "draft PR" in out
    assert "github.com/example/test" in out and "integration" in out
    host.prompt.assert_not_called()
    document = file(host, PLAN.replace("\n", "\r\n"))
    assert "Published" in invoke("plan", "--from", document, "--publish")
    (item,) = saved(host).accepted.values()
    assert preview(item.task.task_id)["recipe"]["planning"] == "reuse"


def test_incomplete_split_has_a_continuation_for_its_parent(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = split(host)
    original = MarkdownIssueProvider.create_planned
    stopper = Mock(side_effect=OSError("offline"))
    monkeypatch.setattr(MarkdownIssueProvider, "create_planned", stopper)
    assert "Resume" in invoke(*command, code=1)
    assert "Finish publication" in invoke("implement", "42", "--preview", code=1)
    monkeypatch.setattr(MarkdownIssueProvider, "create_planned", original)
    assert "Published" in invoke(*command)
    assert preview("42")["target"]["base"] == "trunk"


def test_trying_a_draft_recipe_respects_every_task_in_an_unfinished_split(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = split(host)
    original = MarkdownIssueProvider.create_planned

    def first_only(self: MarkdownIssueProvider, *args: object, **kwargs: object) -> object:
        monkeypatch.setattr(
            MarkdownIssueProvider, "create_planned", Mock(side_effect=OSError("offline"))
        )
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MarkdownIssueProvider, "create_planned", first_only)
    assert "Resume" in invoke(*command, code=1)
    progress = saved(host).publication
    assert progress and not progress.complete
    (child,) = progress.created.values()
    draft = project_setup.resolve_target(host.root).config
    lookup = Mock(wraps=project_setup.resolve_target)
    monkeypatch.setattr(delivery_preview, "resolve_target", lookup)
    with pytest.raises(ConfigError, match="Finish publication"):
        delivery_preview.preview(host.root, "42", draft=draft, extra=Exclusions())
    with pytest.raises(ConfigError, match="A task in this plan is excluded") as refusal:
        hidden = Exclusions(tasks=(child.task_id,))
        delivery_preview.preview(host.root, "42", draft=draft, extra=hidden)
    assert saved(host).id not in str(refusal.value)
    with pytest.raises(ConfigError, match="task file is excluded"):
        hidden = Exclusions(paths=("ISSUES.md",))
        delivery_preview.preview(host.root, "42", draft=draft, extra=hidden)
    # Looking never retires the approval of an initial setup.
    assert lookup.call_args_list
    assert all(call.kwargs["retire"] is False for call in lookup.call_args_list)


def test_trying_a_draft_recipe_never_uses_part_of_a_hidden_split(host: Host) -> None:
    assert "Published" in invoke(*split(host))
    first, second = (item.task.task_id for item in saved(host).accepted.values())
    draft = project_setup.resolve_target(host.root).config
    seen = delivery_preview.preview(host.root, first, draft=draft, extra=Exclusions())
    assert seen.plan
    with pytest.raises(ConfigError, match="A task in this plan is excluded"):
        delivery_preview.preview(host.root, first, draft=draft, extra=Exclusions(tasks=(second,)))


def test_an_obsolete_plan_cannot_block_trying_a_draft_recipe(host: Host) -> None:
    for base in ("integration", "trunk"):
        invoke("plan", "--issue", "42", "--base", base, "--from", file(host))
    git(host.root, "push", "origin", ":refs/heads/integration")
    draft = project_setup.resolve_target(host.root, explicit="trunk").config
    seen = delivery_preview.preview(host.root, "42", draft=draft, extra=Exclusions())
    assert seen.plan and seen.target.base == "trunk"


def test_retrying_draft_rechecks_remote_after_confirmation(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = ("plan", "--resume")
    assert "reviewed" in invoke("plan", "--issue", "42", "--from", file(host))
    command = (*command, saved(host).id, "--drafts")
    real = github.create
    monkeypatch.setattr(github, "create", Mock(side_effect=OSError("no response")))
    assert "Resume" in invoke(*command, code=1)
    create = Mock(wraps=real)
    monkeypatch.setattr(github, "create", create)

    def advance(*args: object) -> bool:
        repo = host.root
        git(repo, "fetch", "origin", "wade/42")
        new = git(repo, "commit-tree", "FETCH_HEAD^{tree}", "-p", "FETCH_HEAD", "-m", "Moved")
        git(repo, "push", "origin", new + ":refs/heads/wade/42")
        return True

    host.prompt.side_effect = advance
    assert "branch" in invoke(*command, code=1)
    create.assert_not_called()
    assert not host.mutations


def test_retry_requires_the_base_confirmed_at_publication(host: Host) -> None:
    assert "reviewed" in invoke("plan", "--issue", "42", "--from", file(host))
    job = saved(host)
    test_delivery.change_base(host, "new.txt", "New base")
    host.drop = "createPullRequest"
    command = ("plan", "--resume", job.id, "--drafts")
    assert "Resume" in invoke(*command, code=1)
    # Simulate a server-side rollback of this fixture's bare origin.
    origin = host.root.parent / "origin.git"
    git(origin, "update-ref", "refs/heads/integration", job.target.revision)
    assert "history" in invoke(*command, code=1)
    assert not saved(host).publication.complete
    assert host.mutations == ["createPullRequest"]


def test_resume_can_narrow_an_unpublished_draft_offer(host: Host) -> None:
    host.prompt.side_effect = [True, False, True]
    initial = invoke(
        "plan", "Tune retries", *smaller_pair(host), "--publish-up-to", "1", "--drafts"
    )
    assert "declined" in initial
    args = ("plan", "--resume", saved(host).id)
    assert "offer" not in json.loads(invoke(*args, "--json"))
    assert "No branches or PRs." in invoke(*args, "--publish", "--preview")
    assert "Published" in invoke(*args, "--publish")
    assert not host.mutations and len(tracker(host).list_tasks()) == 4


def test_tracker_dependency_lines_fail_before_creating_any_task(host: Host) -> None:
    members = smaller_pair(host)
    file(host, PLAN + "\n## Dependencies\n**Depends on:** markdown:42\n", "PLAN-migrate.md")
    before = (host.root / "ISSUES.md").read_bytes()
    assert "## Depends On" in invoke("plan", "Try", *members, "--publish", code=1)
    assert (host.root / "ISSUES.md").read_bytes() == before


def test_refresh_pruned_draft_and_use_the_current_brief(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = host.root
    # A single-branch clone has no tracking ref for the scaffold.
    git(repo, "config", "remote.origin.fetch", "+refs/heads/trunk:refs/remotes/origin/trunk")
    assert "Published" in invoke("plan", "--issue", "42", "--from", file(host), "--drafts")
    head = git(repo, "ls-remote", "origin", "refs/heads/wade/42").split()[0]
    git(repo, "prune", "--expire=now")
    assert subprocess.run(["git", "cat-file", "-e", head], cwd=repo).returncode
    host.pull["body"] = str(host.pull["body"]) + "\n\nCheck the dashboard."
    fake_writer(repo, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../result\n")
    assert "Ready for review" in invoke("implement", "42", "--use-brief")
    run = host.saved()
    assert run.start == head and run.pr == PR and not run.preview.plan
    assert "Bound retries" not in str(host.pull["body"])
    assert "Check the dashboard." in str(host.pull["body"])
    assert "current issue brief" in str(host.pull["body"])

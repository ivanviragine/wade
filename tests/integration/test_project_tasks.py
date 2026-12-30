"""Standalone task commands share the primary tracker with linked deliveries."""

from __future__ import annotations

import json
import os
import subprocess
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.integration.delivery_project import git
from tests.integration.test_delivery import invoke
from wade.config.loader import ConfigError
from wade.config.recipes import parse_settings
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.recipe import DeliveryConfig
from wade.models.task import Task
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import approval, personal, project_tasks, registration, task_status
from wade.utils.filelock import file_lock
from wade.utils.http import HTTPClient

TASKS = """## #42 Retry a timeout

<!-- wade
state: open
labels: complexity:easy
-->

Allow one retry.

## #43 Show a warning

<!-- wade
state: open
labels: complexity:medium
-->

**Depends on:** #42

## #44 Private

<!-- wade
state: open
-->

Confidential.
"""


@pytest.fixture
def tracker(tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_git_repo.resolve()
    (root / ".wade.yml").write_text(
        "version: 3\nprovider: {name: markdown}\nexclude: {tasks: ['44']}\n"
    )
    (root / "ISSUES.md").write_text(TASKS)
    git(root, "add", ".")
    git(root, "commit", "-m", "Set up the tracker")
    monkeypatch.chdir(root)
    return root


def test_registered_reads_follow_the_personal_tracker_from_anywhere(
    tracker: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "ask home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("wade.services.personal_hooks.detected", lambda: ())
    (tracker / "BACKLOG.md").write_text(
        TASKS.replace("Retry a timeout", "Personal retry") + "\n## #45 Ignored\n"
    )
    change = registration.add(
        tracker,
        alias="api",
        hooks=False,
        exclude=(),
        exclude_tasks=("45",),
        provider=registration.connection(ProviderID.MARKDOWN, None, None, None, "BACKLOG.md"),
    )
    personal.save_registry(change.after)
    assert "Retry a timeout" in invoke("task", "read", "42")
    assert "Personal retry" in invoke("task", "read", "--repo", ".", "42")
    monkeypatch.chdir(home)
    rows = json.loads(invoke("task", "list", "--repo", "api", "--deps", "--json"))
    assert {row["number"] for row in rows} == {"42", "43"}
    assert "Personal retry" in invoke("task", "read", "--repo", "api", "42", "--json")
    assert json.loads(invoke("task", "deps", "--repo", "api", "42", "43", "--json")) == [
        {"task": "43", "depends_on": "42"}
    ]
    for number in ("44", "45"):
        assert "excluded" in invoke("task", "read", "--repo", "api", number, code=1)
    assert "Unknown repository" in invoke("task", "list", "--repo", "unknown", code=1)
    invoke("task", "list", "--repo", ".", code=1)


def test_registered_clickup_reads_do_not_fall_back_to_delivery_or_an_excluded_list(
    tracker: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "operator"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    monkeypatch.setattr("wade.services.personal_hooks.detected", lambda: ())
    connection = registration.connection(ProviderID.CLICKUP, "team", "inbox", None, None)
    get = Mock(
        return_value={
            "id": "01A/z",
            "custom_id": "PAY-142",
            "team_id": "team",
            "list": {"id": "inbox"},
            "status": {"status": "Open"},
            "name": "Handle a timeout",
        }
    )
    monkeypatch.setattr(HTTPClient, "get", get)
    monkeypatch.chdir(home)
    for exclusions in ((), ("inbox",)):
        change = registration.add(
            tracker,
            alias="api",
            hooks=False,
            exclude=(),
            provider=connection,
            exclude_lists=exclusions,
        )
        personal.save_registry(change.after)
        if not exclusions:
            row = json.loads(invoke("task", "read", "--repo", "api", "PAY-142", "--json"))
            assert row["number"] == "01A/z"
        else:
            get.reset_mock()
            assert "excluded" in invoke("task", "read", "--repo", "api", "PAY-142", code=1)
            get.assert_not_called()


def test_read_in_linked_checkout_uses_the_primary_tracker(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tracker.parent / "linked"
    git(tracker, "worktree", "add", "-b", "worker", str(other))
    monkeypatch.chdir(other)
    (other / "ISSUES.md").write_text("")
    tasks = json.loads(invoke("task", "list", "--json", "--deps"))
    assert {t["number"] for t in tasks} == {"42", "43"}
    assert next(t for t in tasks if t["number"] == "43")["deps"]["depends_on"] == ["42"]
    assert json.loads(invoke("task", "read", "42", "--json"))["body"] == "Allow one retry."
    assert "excluded" in invoke("task", "read", "44", code=1)
    assert "Show a warning" in invoke("task", "list")
    assert "42" in invoke("task", "deps", "--check", "42", "43")
    assert "42" in invoke("task", "deps", "43", code=1)
    (other / ".wade.yml").write_text("version: 2\nprovider: {name: github}\n")
    assert "provider.name: github" in invoke("board", "items", code=1)
    (other / ".wade.yml").write_text("version: 2\nprovider: {name: markdown}\n")
    assert "Allow one retry." in invoke("task", "read", "42")
    assert "WADE_DECISION" in invoke("task", "create", "--title", "fix: wrong project", code=1)
    assert not (other / "ISSUES.md").read_text()
    assert not git(tracker, "status", "--porcelain")
    config = tracker / ".wade.yml"
    config.write_text("version: 3\ngithub_projects: null\n")
    git(tracker, "commit", "-am", "Broken board settings")
    config.unlink()
    assert "github_projects" in invoke("task", "read", "42", code=1)


def test_list_limit_counts_visible_tasks(tracker: Path) -> None:
    (tracker / ".wade.yml").write_text(
        "version: 3\nprovider: {name: markdown}\nexclude: {tasks: ['42']}\n"
    )
    git(tracker, "commit", "-am", "Hide the first task")
    rows = json.loads(invoke("task", "list", "--limit", "1", "--json"))
    assert [row["number"] for row in rows] == ["43"]


def test_confirm_new_task_and_replace_or_comment_on_the_intended_body(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = (
        "task",
        "create",
        "--title",
        "Document retries",
        "--body",
        "Write notes.",
        "--label",
        "docs",
    )
    assert "WADE_DECISION" in invoke(*args, code=1)
    assert (tracker / "ISSUES.md").read_text() == TASKS
    confirm = Mock(return_value=False)
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", confirm)
    invoke(*args, code=1)
    assert (tracker / "ISSUES.md").read_text() == TASKS
    assert all(
        token in confirm.call_args.args[0] for token in ("ISSUES.md", "Write notes.", "docs")
    )
    confirm.return_value = True
    number = invoke(*args).split()[1]
    assert number not in {"42", "43", "44"}
    created = json.loads(invoke("task", "read", number, "--json"))
    assert created["labels"] == ["docs"] and created["body"] == "Write notes."
    path = tracker.parent / "new content.md"
    path.write_text("Publish the limits.\n")
    invoke("task", "update", number, "--plan-file", str(path))
    assert "Publish the limits." in confirm.call_args.args[0]
    invoke("task", "update", number, "--comment", "Agreed")
    text = invoke("task", "read", number)
    assert "Publish the limits." in text and "Agreed" in text
    assert git(tracker, "status", "--porcelain") == "M ISSUES.md"


def test_markdown_parent_can_be_edited_and_creation_preserves_indentation(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tracker / "ISSUES.md"
    file.write_text(
        TASKS.replace("labels: complexity:medium", "parent: 42\nlabels: complexity:medium")
    )
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    invoke("task", "update", "42", "--plan-file", "README.md")
    assert "parent: 42" in file.read_text()
    assert "Test Repo" in invoke("task", "read", "42")
    task_id = invoke("task", "create", "--title", "Code", "--body", "\n    retry()").split()[1]
    assert json.loads(invoke("task", "read", task_id, "--json"))["body"] == "    retry()"
    previous = file.read_text()
    invoke("task", "create", "--title", "Test", "--label", "docs, urgent", code=1)
    assert file.read_text() == previous


def test_waiting_update_checks_the_current_exclusions(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def waiting(*args: object, **kwargs: object) -> nullcontext[None]:
        config = tracker / ".wade.yml"
        config.write_text(config.read_text().replace("'44'", "'42'"))
        git(tracker, "commit", "-am", "Exclude this task")
        return nullcontext()

    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    monkeypatch.setattr("wade.services.project_tasks.file_lock", waiting)
    assert "changed" in invoke("task", "update", "42", "--comment", "Wait", code=1)
    assert (tracker / "ISSUES.md").read_text() == TASKS


def test_conversation_rechecks_the_task_body(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ("task", "update", "42", "--plan-file", "README.md")
    pending = invoke(*args, code=1)
    answer = pending.split("WADE_DECISION=")[1].split()[0]
    changed = TASKS.replace("one retry", "two retries")
    (tracker / "ISSUES.md").write_text(changed)
    monkeypatch.setenv("WADE_DECISION", answer)
    assert "two retries" in invoke(*args, code=1)
    assert (tracker / "ISSUES.md").read_text() == changed


def test_recheck_task_before_overwriting(tracker: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def changed(*args: object, **kwargs: object) -> bool:
        (tracker / "ISSUES.md").write_text(TASKS.replace("one retry", "two retries"))
        return True

    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", changed)
    message = invoke("task", "update", "42", "--plan-file", "README.md", code=1)
    assert "changed" in message
    assert (tracker / "ISSUES.md").read_text() == TASKS.replace("one retry", "two retries")


@pytest.mark.parametrize("args", [("--plan-file", "README.md"), ("--comment", "A note")])
def test_markdown_rechecks_the_approved_body_under_the_write_lock(
    tracker: Path, monkeypatch: pytest.MonkeyPatch, args: tuple[str, str]
) -> None:
    original = MarkdownIssueProvider.update_task
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))

    def update(
        client: MarkdownIssueProvider,
        number: str,
        *,
        body: str | None,
        expected: Task,
        comment: str | None = None,
    ) -> Task:
        original(client, number, body="A teammate just edited this.")
        return original(client, number, body=body, expected=expected, comment=comment)

    monkeypatch.setattr(MarkdownIssueProvider, "update_task", update)
    assert "changed" in invoke("task", "update", "42", *args, code=1)
    text = (tracker / "ISSUES.md").read_text()
    assert "A teammate just edited this." in text and "A note" not in text


def test_terminal_instructions_do_not_echo_raw_control_characters(tracker: Path) -> None:
    output = invoke("task", "update", "42", "--comment", "Notes\x1b]0;test\x07", code=1)
    assert "WADE_DECISION" in output and "\x07" not in output and "\x1b" not in output


def test_project_items_checks_the_configured_provider(tracker: Path) -> None:
    assert "provider.name: github" in invoke("board", "items", code=1)


def test_github_issue_commands_cannot_inherit_another_gh_repo(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tracker / ".wade.yml").write_text("version: 3\n")
    git(tracker, "commit", "-am", "Use origin issues")
    git(tracker, "remote", "add", "origin", "https://github.com/team/app.git")
    monkeypatch.setenv("GH_REPO", "someone/else")
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    url = "https://github.com/team/app/issues/42"
    raw = {"number": 42, "html_url": url, "url": url, "title": "Fix retries"}
    actions: list[str] = []

    def command(args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        output = ""
        if args[:2] == ["gh", "api"]:
            assert args[2:] == ["--hostname", "github.com", "repos/team/app/issues/42"]
            output = json.dumps(raw)
        else:
            assert args[:2] == ["gh", "issue"]
            assert args[args.index("--repo") + 1] == "github.com/team/app"
            actions.append(args[2])
            if args[2] == "list":
                output = json.dumps([raw])
            elif args[2] == "create":
                output = url
            elif args[2] == "edit":
                key = TaskKey(provider=ProviderID.GITHUB, scope="github.com/team/app", task_id="42")
                with (
                    pytest.raises(BlockingIOError),
                    file_lock(task_status.lock_path(key), blocking=False, create_parent=False),
                ):
                    pytest.fail("A second local writer acquired the task during the edit.")
                raw["body"] = Path(args[args.index("--body-file") + 1]).read_text()
            elif args[2] == "comment":
                assert "Looks good" in args
            else:
                raise AssertionError(args)
        return subprocess.CompletedProcess(args, 0, output)

    monkeypatch.setattr("wade.providers.github.run", command)
    assert "Fix retries" in invoke("task", "list")
    assert "42" in invoke("task", "create", "--title", "Fix retries")
    invoke("task", "update", "42", "--comment", "Looks good", "--plan-file", "README.md")
    assert actions == ["list", "create", "edit", "comment"]
    raw["pull_request"] = {}
    assert "pull request" in invoke("task", "update", "42", "--comment", "Do not send", code=1)
    assert actions.count("comment") == 1


def test_clickup_filters_aliases_and_writes_only_the_verified_native_id(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tracker / ".wade.yml").write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team, list_id: tray}}\n"
        "exclude: {tasks: [PAY-100], lists: [hidden]}\n"
    )
    git(tracker, "commit", "-am", "Use team tracker")
    task = {
        "team_id": "team",
        "list": {"id": "tray", "name": "Payments"},
        "due_date": "1800000000000",
        "priority": {"id": "2"},
        "status": {"status": "Open"},
        "name": "Fix retries",
        "id": "01A/z",
        "custom_id": "PAY-142",
        "assignees": [{"id": 81}],
    }

    def lookup(path: str, **kwargs: object) -> dict[str, object]:
        if path == "/api/v2/user":
            return {"user": {"id": "81"}}
        if path == "/api/v2/team/team/task":
            return {
                "tasks": [
                    task,
                    {**task, "id": "200", "name": "Restricted", "custom_id": "PAY-100"},
                    {**task, "id": "201", "name": "Private", "list": {"id": "hidden"}},
                ]
            }
        if path == "/api/v2/task/002":
            return {
                **task,
                "id": "002",
                "custom_id": "PAY-143",
                "markdown_description": "**Depends on:** clickup:PAY-142",
            }
        return task

    post = Mock(return_value=task)
    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=lookup))
    monkeypatch.setattr(HTTPClient, "post", post)
    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    assert [t["number"] for t in json.loads(invoke("task", "list", "--json"))] == ["01A/z"]
    with project_tasks.access(tracker) as source:
        [listed] = project_tasks.tasks(source, "open", 5)
    # People search for the workspace's own ID. A saved record keeps only the exact one.
    assert listed.custom_id == "PAY-142" and "PAY-142" not in listed.model_dump_json()
    assert listed.native_status == "Open" and listed.list_name == "Payments"
    assert listed.priority == "High"
    assert listed.due == datetime.fromtimestamp(1800000000, UTC).astimezone().date()
    assert "Payments" not in listed.model_dump_json()
    assert "002 depends on 01A/z" in invoke("task", "deps", "01A/z", "002")
    assert "01A/z" in invoke("task", "create", "--title", "Fix retries")
    assert post.call_args.args == ("/api/v2/list/tray/task",)
    assert post.call_args.kwargs["json"]["assignees"] == [81]
    invoke("task", "update", "PAY-142", "--comment", "Proceed")
    assert post.call_args.args == ("/api/v2/task/01A%2Fz/comment",)
    assert "excluded" in invoke("task", "read", "PAY-100", code=1)
    task["list"] = {"id": "hidden"}
    assert "excluded" in invoke("task", "update", "PAY-142", "--comment", "Stop", code=1)
    assert post.call_count == 2


@pytest.mark.parametrize("missing", ["body", "label", "lookup"])
def test_creation_identifies_the_new_task_when_readback_fails(
    tracker: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    original = MarkdownIssueProvider.read_task

    def read(client: MarkdownIssueProvider, number: str) -> Task:
        if missing == "lookup":
            raise TimeoutError
        task = original(client, number)
        return task.model_copy(update={"body": ""} if missing == "body" else {"labels": []})

    monkeypatch.setattr(MarkdownIssueProvider, "read_task", read)
    output = invoke(
        "task", "create", "--title", "Add notes", "--body", "Help", "--label", "docs", code=1
    )
    title = next(
        line
        for line in (tracker / "ISSUES.md").read_text().splitlines()
        if line.endswith("Add notes")
    )
    assert title.split()[1].removeprefix("#") in output
    assert "before retrying" in output


@pytest.mark.parametrize("text", ["## #50 Another task\n\nUnintended", "Unclosed example\n```\n"])
def test_a_comment_cannot_add_or_hide_other_markdown_tasks(
    tracker: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    invoke("task", "update", "42", "--comment", text, code=1)
    assert (tracker / "ISSUES.md").read_text() == TASKS


def test_last_task_cannot_hide_the_next_created_task(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tracker / "ISSUES.md"
    single = TASKS.partition("## #43")[0]
    file.write_text(single)
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    assert "fences" in invoke("task", "update", "42", "--comment", "Example\n~~~", code=1)
    assert file.read_text() == single
    invoke("task", "create", "--title", "Next task")
    assert "Next task" in invoke("task", "list")


def test_pasted_heading_cannot_replace_an_existing_markdown_task(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    invoke("task", "update", "43", "--comment", "## #44 Another task\n\n~~~", code=1)
    assert (tracker / "ISSUES.md").read_text() == TASKS


def test_an_open_fence_in_an_existing_task_does_not_stop_unrelated_edits(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tracker / "ISSUES.md"
    file.write_text(TASKS + "\n~~~\n")
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    invoke("task", "update", "42", "--comment", "Ready")
    assert "Ready" in file.read_text() and file.read_text().endswith("~~~\n")


def test_invalid_markdown_comment_leaves_the_approved_body_replacement_unwritten(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    path = tracker.parent / "plan.md"
    path.write_text("New plan.")
    output = invoke(
        "task", "update", "42", "--plan-file", str(path), "--comment", "## #50 Oops", code=1
    )
    assert "unchanged" in output
    assert (tracker / "ISSUES.md").read_text() == TASKS


def test_task_dependency_check_reports_a_cycle_without_writing(tracker: Path) -> None:
    text = TASKS.replace("Allow one retry.", "**Depends on:** #43")
    (tracker / "ISSUES.md").write_text(text)
    assert "cycle" in invoke("task", "deps", "42", "43", code=1)
    assert (tracker / "ISSUES.md").read_text() == text


def test_shared_markdown_file_outside_the_checkout(
    tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tracker.parent / "Shared.md"
    shared.write_text(TASKS)
    (tracker / ".wade.yml").write_text(
        "version: 3\nprovider: {name: markdown, settings: {path: "
        + json.dumps(str(shared))
        + "}}\n"
    )
    git(tracker, "commit", "-am", "Use central tracker")
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    prompt = Mock(return_value=True)
    monkeypatch.setattr(approval.prompts, "confirm", prompt)
    invoke("task", "update", "43", "--comment", "Received")
    assert str(shared) in prompt.call_args.args[0]
    assert "Received" in shared.read_text()
    assert (tracker / "ISSUES.md").read_text() == TASKS


def test_board_preferences_survive_saving_and_reopening_delivery() -> None:
    config = parse_settings(
        b"version: 3\ngithub_projects:\n  target: {owner: team, kind: organization, number: 7}\n"
    )
    assert DeliveryConfig.model_validate_json(config.model_dump_json()) == config
    with pytest.raises(ConfigError, match="github_projects"):
        parse_settings(b"version: 3\ngithub_projects: null\n")


@pytest.fixture
def registered_tracker(tracker: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    home = tmp_path / "ask"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("wade.services.personal_hooks.detected", lambda: ())
    change = registration.add(
        tracker,
        alias="api",
        hooks=False,
        exclude=(),
        provider=registration.connection(ProviderID.MARKDOWN, None, None, None, "PERSONAL.md"),
    )
    personal.save_registry(change.after)
    monkeypatch.chdir(home)
    return tracker


def test_chat_draft_uses_the_project_tracker_and_only_its_last_preview(
    registered_tracker: Path,
) -> None:
    args = ("task", "create", "--repo", "api", "--json")
    file = registered_tracker / "ISSUES.md"
    first = json.loads(invoke(*args, "--title", "Draft", "--preview"))
    text = "On Settings\n\nKeep the configured model."
    args += ("--title", "  Model resets  ", "--body", text, "--label", "bug")
    final = json.loads(invoke(*args, "--preview"))
    [receipt] = (Path.home() / ".wade/personal/task-drafts").glob("*.json")
    assert json.loads(receipt.read_text())["id"] == final["id"] and "expires" not in final
    assert final["draft"] == {"title": "Model resets", "body": text, "labels": ["bug"]}
    assert (final["project"], final["provider"], final["destination"]) == (
        "api",
        "markdown",
        str(file),
    )
    assert "binding" not in final and final["list_id"] is None
    assert "changed" in invoke(*args, "--apply", first["id"], code=1)
    changed = json.loads(invoke(*args, "--apply", final["id"], "--label", "Changed", code=1))
    assert changed["changed"] and changed["id"] != final["id"]
    assert changed["draft"]["labels"] == ["bug", "Changed"]
    assert "already used" in invoke(*args, "--apply", final["id"], code=1)
    args += ("--label", "Changed")
    final = changed
    assert "Choose" in invoke(*args, "--apply", final["id"], "--preview", code=2)
    assert "changed" in invoke(*args, "--apply", "not-a-preview", code=1)
    assert file.read_text() == TASKS
    assert json.loads(invoke(*args, "--apply", final["id"]))["title"] == "Model resets"
    assert "already used" in invoke(*args, "--apply", final["id"], code=1)
    assert file.read_text().count("Model resets") == 1 and text in file.read_text()
    assert not (registered_tracker / "PERSONAL.md").exists()


def test_preview_shows_the_file_and_catches_later_edits(registered_tracker: Path) -> None:
    path = Path("draft.md")
    path.write_text("Changing the theme\nresets the language.")
    args = ("task", "create", "--repo", "api", "--title", "Language", "--body-file", str(path))
    message = invoke(*args, "--preview")
    assert "api · markdown" in message and path.read_text() in message
    identifier = message.split("--apply ")[-1].strip()
    path.write_text("Different text")
    revised = invoke(*args, "--apply", identifier, code=1)
    assert "Different text" in revised and "changed" in revised and "--apply" in revised
    assert (registered_tracker / "ISSUES.md").read_text() == TASKS


def test_chat_draft_rechecks_registration_and_delivery_destination(
    registered_tracker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(registered_tracker)
    args = ("task", "create", "--json", "--title", "Only here")
    pending = json.loads(invoke(*args, "--repo", ".", "--preview"))
    config = registered_tracker / ".wade.yml"
    config.write_text("version: 3\nprovider: {name: markdown, settings: {path: OTHER.md}}\n")
    git(registered_tracker, "commit", "-am", "Switch tracker")
    changed = json.loads(invoke(*args, "--apply", pending["id"], code=1))
    assert changed["changed"] and changed["destination"].endswith("OTHER.md")
    assert changed["id"] != pending["id"]
    assert not (registered_tracker / "OTHER.md").exists()
    assert (registered_tracker / "ISSUES.md").read_text() == TASKS


def test_old_registration_can_create_a_confirmed_task(
    registered_tracker: Path,
) -> None:
    args = ("task", "create", "--repo", "api", "--json", "--title", "Fix retries")
    pending = json.loads(invoke(*args, "--preview"))
    state = personal.registry()
    [enabled] = state.projects
    earlier = type(enabled).model_validate(enabled.model_dump(exclude={"chat_tasks"}))
    personal.save_registry(state.model_copy(update={"projects": (earlier,)}))
    assert "Fix retries" in invoke(*args, "--apply", pending["id"])
    assert "already used" in invoke(*args, "--apply", pending["id"], code=1)
    assert (registered_tracker / "ISSUES.md").read_text().count("Fix retries") == 1


def test_task_approval_survives_two_hours_and_cannot_apply_twice(registered_tracker: Path) -> None:
    args = ("task", "create", "--repo", "api", "--json", "--title", "Fix retries")
    pending = json.loads(invoke(*args, "--preview"))
    [receipt] = (Path.home() / ".wade/personal/task-drafts").glob("*.json")
    earlier = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
    os.utime(receipt, (earlier, earlier))
    assert "Fix retries" in invoke(*args, "--apply", pending["id"])
    other = json.loads(invoke(*args, "--preview"))
    assert other["id"] != pending["id"]
    assert "changed" in invoke(*args, "--apply", pending["id"], code=1)
    assert (registered_tracker / "ISSUES.md").read_text().count("Fix retries") == 1


def test_chat_creation_cannot_replay_after_lost_clickup_response(
    registered_tracker: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = registered_tracker / ".wade.yml"
    config.write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team, list_id: tray}}\n"
    )
    git(registered_tracker, "commit", "-am", "Use team tracker")
    viewer = Mock(return_value={"user": {"id": 81}})
    monkeypatch.setattr(HTTPClient, "get", viewer)
    post = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(HTTPClient, "post", post)
    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    args = ("task", "create", "--repo", "api", "--json", "--title", "Fix retries")
    pending = json.loads(invoke(*args, "--preview"))
    assert (pending["provider"], pending["destination"], pending["list_id"]) == (
        "clickup",
        "team",
        "tray",
    )
    assert pending["assignee_ids"] == [81]
    viewer.return_value = {"user": {"id": 82}}
    changed = json.loads(invoke(*args, "--apply", pending["id"], code=1))
    assert changed["changed"] and changed["assignee_ids"] == [82]
    assert "already used" in invoke(*args, "--apply", pending["id"], code=1)
    explicit = json.loads(invoke(*args, "--assignee", "82", "--apply", changed["id"], code=1))
    assert explicit["changed"] and explicit["draft"]["assignees"] == ["82"]
    updated = json.loads(invoke(*args, "--unassigned", "--apply", explicit["id"], code=1))
    assert updated["changed"] and updated["assignee_ids"] == []
    post.assert_not_called()
    assert "before retrying" in invoke(*args, "--unassigned", "--apply", updated["id"], code=1)
    assert "already used" in invoke(*args, "--unassigned", "--apply", updated["id"], code=1)
    post.assert_called_once()


@pytest.fixture
def clickup_users(tracker: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    (tracker / ".wade.yml").write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team, list_id: tray}}\n"
    )
    git(tracker, "commit", "-am", "Use ClickUp")
    task: dict[str, object] = {
        "id": "01A/z",
        "custom_id": "PAY-142",
        "team_id": "team",
        "list": {"id": "tray"},
        "name": "Fix retries",
        "status": {"status": "Open"},
        "assignees": [{"id": 11}, {"id": "22"}],
    }

    def lookup(path: str, **kwargs: object) -> dict[str, object]:
        if path == "/api/v2/user":
            return {"user": {"id": 33}}
        assert path in {"/api/v2/task/PAY-142", "/api/v2/task/01A%2Fz"}
        return task

    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=lookup))
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=True))
    return task


def test_create_clickup_with_explicit_assignees_or_none(
    clickup_users: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    post = Mock(return_value=clickup_users)
    monkeypatch.setattr(HTTPClient, "post", post)
    args = ("task", "create", "--title", "Fix retries")
    invoke(*args, "--assignee", "11", "--assignee", "22,11")
    assert post.call_args.kwargs["json"]["assignees"] == [11, 22]
    assert "details differ" in invoke(*args, "--assignee", "33", code=1)
    clickup_users["assignees"] = []
    invoke(*args, "--unassigned")
    assert "assignees" not in post.call_args.kwargs["json"]
    monkeypatch.setattr(HTTPClient, "get", Mock(return_value={}))
    assert "user ID" in invoke(*args, code=1)
    assert post.call_count == 3


def test_clickup_assigns_by_delta_and_checks_after_a_lost_reply(
    clickup_users: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    def write(path: str, **kwargs: object) -> None:
        assert path == "/api/v2/task/01A%2Fz"
        clickup_users["assignees"] = [{"id": 22}, {"id": 33}]
        clickup_users["markdown_description"] = "New body"
        raise TimeoutError

    put = Mock(side_effect=write)
    monkeypatch.setattr(HTTPClient, "put", put)
    (Path.cwd() / "body.md").write_text("New body")
    args = ("task", "update", "PAY-142")
    invoke(*args, "--assignee", "me,22", "--remove-assignee", "11", "--plan-file", "body.md")
    put.assert_called_once_with(
        "/api/v2/task/01A%2Fz",
        json={"markdown_content": "New body", "assignees": {"add": [33], "rem": [11]}},
    )
    invoke(*args, "--assignee", "me")
    put.assert_called_once()
    put.side_effect = lambda *a, **kw: clickup_users.update(assignees=[])
    invoke(*args, "--unassigned")
    assert put.call_args.kwargs["json"] == {"assignees": {"add": [], "rem": [22, 33]}}


def test_clickup_rechecks_assignments_and_blocks_uncertain_followups(
    clickup_users: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ("task", "update", "PAY-142", "--assignee", "me")
    put, post = Mock(), Mock()
    monkeypatch.setattr(HTTPClient, "put", put)
    monkeypatch.setattr(HTTPClient, "post", post)
    assert "same" in invoke(*args, "--remove-assignee", "33", code=1)
    monkeypatch.setattr(approval.prompts, "confirm", Mock(return_value=False))
    assert "Cancelled" in invoke(*args, code=1)

    def change(*args: object, **kwargs: object) -> bool:
        clickup_users["assignees"] = [{"id": 11}]
        return True

    monkeypatch.setattr(approval.prompts, "confirm", change)
    assert "changed" in invoke(*args, code=1)
    put.assert_not_called()
    assert "verified" in invoke(*args, "--comment", "Done", code=1)
    post.assert_not_called()
    clickup_users["group_assignees"] = [{"id": "team"}]
    assert "group" in invoke(*args, code=1)
    put.assert_called_once()


def test_assignee_flags_do_not_change_other_trackers_or_status(tracker: Path) -> None:
    assert "only available for ClickUp" in invoke(
        "task", "create", "--title", "Test", "--assignee", "me", code=1
    )
    args = ("task", "update", "42")
    assert "only available for ClickUp" in invoke(*args, "--unassigned", code=1)
    for bad in ("0", "bad", "1,", "-2", "1.5"):
        assert "numeric" in invoke(*args, "--assignee", bad, code=2)
    assert "separately" in invoke(*args, "--assignee", "me", "--unassigned", code=2)
    assert "separately" in invoke(*args, "--remove-assignee", "11", "--status", "Done", code=2)


@pytest.mark.parametrize("create", [True, False])
def test_clickup_account_change_during_confirmation_blocks_assignment(
    clickup_users: dict[str, object], monkeypatch: pytest.MonkeyPatch, create: bool
) -> None:
    post, put = Mock(), Mock()
    monkeypatch.setattr(HTTPClient, "post", post)
    monkeypatch.setattr(HTTPClient, "put", put)
    monkeypatch.setattr(
        "wade.providers.clickup.ClickUpProvider.viewer", Mock(side_effect=["33", "44"])
    )
    args = ("create", "--title", "New") if create else ("update", "PAY-142", "--assignee", "me")
    assert "account changed" in invoke("task", *args, code=1)
    post.assert_not_called()
    put.assert_not_called()

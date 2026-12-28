"""Exercise an opt-in GitHub board against the actual task and GraphQL clients."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from tests.integration import test_daily, test_delivery_status
from tests.integration.test_daily import ORIGIN, cli, git, github, pull, result
from wade.config.loader import ConfigError
from wade.config.recipes import parse_settings
from wade.models.project import StatusBoard
from wade.services import cockpit, preferences, project_setup, task_status

project = test_daily.project
host = test_delivery_status.host

CONFIG = """version: 3
provider:
  name: github
  status_board: {owner: acme, kind: organization, number: 7}
  status_aliases:
    in_progress: [Building, In progress]
    in_review: [Reviewing]
  status_rules:
    started: {mode: automatic}
    ready: {mode: automatic}
    draft: {mode: suggest}
"""
ISSUE = {
    "number": 42,
    "state": "OPEN",
    "title": "Retry checkout",
    "url": ORIGIN + "/issues/42",
    "assignees": {"nodes": [{"login": "dev"}]},
    "blockedBy": {"nodes": []},
    "labels": {"nodes": []},
}
OPTIONS = {
    "todo": "Todo",
    "build": "Building",
    "review": "Reviewing",
    "hold": "Blocked",
    "done": "Done",
}


def page(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"nodes": list(nodes), "pageInfo": {"hasNextPage": False}}


class Board:
    """A card already on the project. The issue endpoint must always be read-only."""

    def __init__(self) -> None:
        self.writes: list[str] = []
        self.calls = 0
        self.repository = "Acme/Client"
        self.writable = True
        self.denied = False
        self.field = {
            "id": "field",
            "name": "Status",
            "isIssueField": False,
            "dataType": "SINGLE_SELECT",
            "options": [{"id": k, "name": v} for k, v in OPTIONS.items()],
        }
        self.card: dict[str, Any] = {
            "id": "card",
            "isArchived": False,
            "project": {"id": "p"},
            "value": {"field": {"id": "field"}, "optionId": "todo"},
        }
        self.issue: dict[str, Any] = {
            "number": 42,
            "state": "OPEN",
            "id": "issue",
            "projectItems": page(self.card),
        }
        self.lost = False
        self.replaced = False

    @staticmethod
    def read_issue(args: list[str], **kwargs: Any) -> Mock:
        assert args[:4] == ["gh", "api", "--hostname", "github.com"]
        assert "repos/acme/client/issues/42" in args and "PATCH" not in args
        issue = dict(ISSUE, state="open", body="One retry", labels=[], html_url=ISSUE["url"])
        return Mock(returncode=0, stdout=json.dumps(issue))

    def __call__(self, args: list[str], **kwargs: Any) -> Mock:
        assert args == ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"]
        assert kwargs["retries"] == 0 and 0 < kwargs["timeout"] <= 10
        self.calls += 1
        if self.denied:
            return Mock(returncode=1, stdout="", stderr="FORBIDDEN · permission denied")
        query = json.loads(kwargs["input_text"])
        code, variables = query["query"], query["variables"]
        project = {
            "id": "p",
            "title": "Tasks",
            "url": "https://github.com/orgs/acme/projects/7",
            "viewerCanUpdate": self.writable,
        }
        if "fragment CardIssue" in code:
            assert "i0:issue(number:42)" in code and "includeArchived:false" in code
            owner, repo = self.repository.lower().split("/")
            assert variables == {
                "owner": owner,
                "name": repo,
                "field": "Status",
                "login": "acme",
                "number": 7,
            }
            data = {
                "organization": {"projectV2": dict(project, fields=page(self.field))},
                "repository": {"nameWithOwner": self.repository, "i0": self.issue},
            }
            if "i1:issue(number:43)" in code:
                data["repository"]["i1"] = dict(
                    self.issue,
                    number=43,
                    id="other-issue",
                    projectItems=page(self.card, dict(self.card, id="other-card")),
                )
        elif "projectV2(number:" in code:
            assert variables == {"owner": "acme", "number": 7}
            owner = "user" if "user(login:$owner)" in code else "organization"
            data = {owner: {"projectV2": project}}
        elif "fields(first:" in code:
            assert variables["id"] == "p"
            data = {"node": {"id": "p", "fields": page(self.field)}}
        else:
            assert "mutation" in code and "singleSelectOptionId:$option" in code
            choice = variables["option"]
            assert choice in {o["id"] for o in self.field["options"]} and choice != "done"
            assert variables == {"item": "card", "field": "field", "project": "p", "option": choice}
            self.writes.append(choice)
            self.card["value"] = {"field": {"id": "field"}, "optionId": choice}
            if self.replaced:
                self.card["id"] = "new-card"
            if self.lost:
                raise subprocess.TimeoutExpired(args, 1)
            data = {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "card"}}}
        return Mock(returncode=0, stdout=json.dumps({"data": data}), stderr="")


@pytest.fixture
def board(project: Path, monkeypatch: pytest.MonkeyPatch) -> Board:
    remote = Board()
    git("remote", "add", "origin", ORIGIN)
    git("switch", "-qc", "retry")
    (project / ".wade.yml").write_text(CONFIG)
    git("add", ".wade.yml")
    git("commit", "-qm", "Choose the project board")
    github(monkeypatch, [], [ISSUE])
    monkeypatch.setattr("wade.providers.github.run", remote.read_issue)
    monkeypatch.setattr("wade.providers.github_projects.run", remote)
    monkeypatch.setattr(project_setup, "confirm_action", lambda *_: True)
    assert project_setup.save_setup(project_setup.propose(project), draft_only=False)
    cli("repo", "add", "--as", "client")
    return remote


def test_board_start_ready_draft_manual_and_discovery(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = result("config", "board", "--owner", "acme", "--number", "7")
    assert [item["name"] for item in view["items"]] == list(OPTIONS.values())
    assert task_status.choices("client") == ("Todo", "Building", "Reviewing", "Blocked")
    assert not board.writes
    before = board.calls
    work = result("start", "42")
    assert "Verified" in work["status_result"], work
    # Six independently fresh observations (including readback) and one write.
    assert board.calls - before <= 7
    assert work["task"]["status"] == "open" and work["task"]["board_status"] == "Building"
    assert "board" not in work["task"]
    assert board.writes == ["build"]
    opened = pull()
    github(monkeypatch, [opened], [ISSUE])
    before = board.calls
    ready = result("today")["work"][0]
    assert board.calls == before + 1
    assert ready["suggestion"] == "Reviewing" and ready["status_event"] == "ready"
    calls = board.calls
    offline = result("status", "--offline")["work"][0]
    assert not offline["suggestion"]
    assert offline["task"]["board_status"] == "Building"
    view = cockpit.overview("client", offline=True, quota=None).model_dump(mode="json")
    shown = view["cards"][0]["work"]["task"]
    assert shown["board_status"] == "Building" and shown["status"] == "open"
    assert "board" not in shown
    assert board.calls == calls and board.writes == ["build"]
    assert "Verified" in cli("task", "sync", "42", "--pr", "107")
    github(monkeypatch, [dict(opened, isDraft=True)], [ISSUE])
    assert result("status")["work"][0]["suggestion"] == "Building"
    assert "Verified" in cli("task", "update", "42", "--status", "Building", "--apply")
    assert "Verified" in cli("task", "move", "42", "Blocked", "--apply")
    assert "Already" in cli("task", "move", "42", "Blocked", "--apply")
    cli("task", "move", "42", "Done", "--apply", ok=False)
    cli("task", "update", "42", "--status", "Done", "--apply", ok=False)
    assert board.writes == ["build", "review", "build", "hold"]


@pytest.mark.parametrize("answer", ["--dismiss", "--snooze"])
def test_unavailable_board_preserves_a_previous_answer(
    board: Board, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    cli("start", "42")
    github(monkeypatch, [pull()], [ISSUE])
    cli("task", "update", "42", "--status", "Reviewing", "--pr", "107", answer)
    assert not result("today")["work"][0]["suggestion"]
    board.denied = True
    assert not result("today")["work"][0]["suggestion"]
    board.denied = False
    assert not result("today")["work"][0]["suggestion"]
    assert board.writes == ["build"]


def test_missed_project_grant_explains_the_next_step(board: Board) -> None:
    board.denied = True
    assert "read:project" in cli("config", "board", "--owner", "acme", "--number", "7", ok=False)
    assert "project" in cli("task", "move", "42", "Reviewing", "--apply", ok=False)
    assert not board.writes


def test_two_checkouts_do_not_treat_an_unknown_card_as_a_different_one(
    project: Path, board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("link", "42")
    second = project.parent / "clone"
    git("clone", "-q", "--local", str(project), str(second))
    monkeypatch.chdir(second)
    git("remote", "set-url", "origin", ORIGIN)
    (second / ".wade.yml").write_text("version: 3\nprovider: {name: github}\n")
    cli("repo", "add", "--as", "other")
    cli("link", "42")
    work = result("status")["work"][0]
    assert not work["uncertain"] and not work["suggestion"]
    assert not board.writes


def test_bad_card_on_another_issue_does_not_disable_the_whole_board(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    github(monkeypatch, [], [ISSUE, dict(ISSUE, number=43, url=ORIGIN + "/issues/43")])
    tasks = {
        item["task"]["key"]["task_id"]: item["task"]["board_status"]
        for item in result("status")["work"]
        if item["task"]
    }
    assert tasks == {"42": "Todo", "43": None}
    assert board.calls == 1 and not board.writes


def test_empty_card_is_distinct_from_the_open_issue_state(board: Board) -> None:
    board.field["options"].append({"id": "open", "name": "Open"})
    board.card["value"] = None
    assert "Verified" in cli("task", "move", "42", "Open", "--apply")
    assert "Already" in cli("task", "move", "42", "Open", "--apply")
    assert board.writes == ["open"]


def test_an_empty_card_can_start_work_even_if_open_is_the_first_active_column(
    board: Board, project: Path
) -> None:
    config = CONFIG.replace(
        "    in_progress: [Building, In progress]", "    todo: [Queued]\n    in_progress: [Open]"
    )
    (project / ".wade.yml").write_text(config)
    assert project_setup.save_setup(project_setup.propose(project), draft_only=False)
    board.field["options"].append({"id": "open", "name": "Open"})
    board.card["value"] = None
    assert "Verified" in result("start", "42")["status_result"]
    assert board.writes == ["open"]


def test_correct_a_done_card_only_while_the_issue_is_open(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    board.card["value"]["optionId"] = "done"
    assert "Verified" in cli("task", "move", "42", "Building", "--apply")
    assert board.writes == ["build"]
    cli("task", "move", "42", "Done", "--apply", ok=False)
    closed = dict(ISSUE, state="closed", labels=[], html_url=ISSUE["url"])
    monkeypatch.setattr(
        "wade.providers.github.run",
        Mock(return_value=Mock(returncode=0, stdout=json.dumps(closed))),
    )
    assert "open task" in cli("task", "move", "42", "Reviewing", "--apply", ok=False)
    assert board.writes == ["build"]


def test_board_block_is_visible_but_can_be_corrected_by_hand(board: Board) -> None:
    board.card["value"]["optionId"] = "hold"
    assert result("start", "42")["task"]["blocked"]
    assert result("next")["action"] is None
    assert "Blocked" in cli("today", "--offline")
    assert not board.writes
    assert "Verified" in cli("task", "move", "42", "Building", "--apply")


@pytest.mark.parametrize(
    "invalid",
    ["missing", "archived", "duplicate", "field", "option", "read-only", "issue", "incomplete"],
)
def test_unavailable_board_does_not_block_issue_reads_or_fall_back_to_closing(
    board: Board, invalid: str
) -> None:
    if invalid == "missing":
        board.issue["projectItems"] = page()
    elif invalid == "archived":
        board.card["isArchived"] = True
    elif invalid == "duplicate":
        board.issue["projectItems"] = page(board.card, dict(board.card, id="another"))
    elif invalid == "field":
        board.card["value"]["field"]["id"] = "changed"
    elif invalid == "option":
        board.card["value"]["optionId"] = "removed"
    elif invalid == "read-only":
        board.writable = False
    elif invalid == "issue":
        board.issue["number"] = 43
    else:
        board.issue["projectItems"]["pageInfo"]["hasNextPage"] = True
    task = result("start", "42")
    assert not task["suggestion"] and task["task"]["status"] == "open"
    cli("task", "move", "42", "Reviewing", "--apply", ok=False)
    assert not board.writes


def test_card_identity_checked_before_and_after_write(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    def replace(*_: Any) -> bool:
        board.card["id"] = "other-card"
        return True

    monkeypatch.setattr("wade.services.approval.confirm_action", replace)
    assert "changed" in cli("task", "move", "42", "Building", ok=False)
    assert not board.writes
    board.card["id"] = "card"
    board.lost = True
    assert "Verified" in cli("task", "move", "42", "Building", "--apply")
    board.replaced = True
    assert "did not confirm" in cli("task", "move", "42", "Reviewing", "--apply", ok=False)
    assert board.writes == ["build", "review"]


def test_choose_a_personal_project_on_the_issues_host(project: Path, board: Board) -> None:
    target = ("config", "board", "--owner", "acme", "--number", "7")
    board.field["name"] = "Delivery"
    assert "Reviewing" in cli(*target, "--kind", "user", "--field", "Delivery")
    calls = board.calls
    assert "organization or user" in cli(*target, "--kind", "team", ok=False)
    with pytest.raises(ValueError, match="GitHub host"):
        preferences.board_options(
            project, StatusBoard(owner="acme", number=7, kind="user", hostname="other.invalid")
        )
    assert board.calls == calls


def test_board_discovery_validates_field_and_aliases(board: Board) -> None:
    target = ("config", "board", "--owner", "acme", "--number", "7")
    board.field["isIssueField"] = True
    assert "project-owned" in cli(*target, ok=False)
    board.field["isIssueField"] = False
    board.field["options"].append({"id": "other", "name": "building"})
    assert "share a name" in cli(*target, ok=False)
    assert not board.writes
    with pytest.raises(ConfigError):
        parse_settings(CONFIG.replace("name: github", "name: markdown").encode())
    with pytest.raises(ConfigError):
        parse_settings((CONFIG + "    merged: {status: Done}\n").encode())


def test_managed_run_moves_the_card_and_closes_the_issue_separately(
    host: test_delivery_status.Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = Board()
    board.repository = "Example/Test"
    monkeypatch.setattr("wade.providers.github_projects.run", board)
    policy = (
        ", status_board: {owner: acme, kind: organization, number: 7}, "
        "status_rules: {started: {mode: automatic, status: Building}, "
        "ready: {mode: automatic, status: Reviewing}, merged: {mode: automatic}}"
    )
    issue, closures = test_delivery_status.issue_project(host, monkeypatch, policy=policy)
    assert board.writes == ["build", "review"]
    assert not closures and issue["state"] == "open"
    board.card["value"]["optionId"] = "done"
    assert "Verified" in task_status.preapproved(host.saved(), "merged")
    assert issue["state"] == "closed" and closures == ["42"]
    assert board.writes == ["build", "review"]

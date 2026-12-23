"""Exercise the settings editor and task controls through a real loopback cockpit."""

from __future__ import annotations

import shlex
from pathlib import Path
from queue import Queue
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from tests.integration import test_board_status, test_cockpit_actions, test_daily, test_status_rules
from tests.integration.test_cockpit_actions import browser, refresh
from tests.integration.test_daily import cli, git, github, pull
from wade.cli.cockpit import _execute
from wade.git.checkout import checkout_locations
from wade.models.cockpit_settings import OracleOperation, SetupOperation
from wade.services import approval, oracle, personal, project_setup
from wade.services.cockpit_server import CockpitServer
from wade.utils.http import HTTPClient

project = test_daily.project
board = test_board_status.board


def settings(tab: httpx.Client, action: str, target: str = ".", **data: object) -> dict[str, Any]:
    args = {} if action == "projects" else {"project": target}
    response = tab.post("/api/settings", json={"action": action, **args, **data})
    assert response.status_code == 200, response.text
    return response.json()


def finish(ui: CockpitServer, tab: httpx.Client, pending: dict[str, Any]) -> dict[str, Any]:
    assert ui.operator and pending["running"]
    item = ui.operator.get_nowait()
    assert isinstance(item, (SetupOperation, OracleOperation)) and item.id == pending["ticket"]
    ui.results[item.id] = _execute(item)
    return tab.post("/api/progress", json={"id": item.id}).raise_for_status().json()


def test_oracle_settings_and_scoped_terminal_launch(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "demo")
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    launch = Mock(return_value=0)
    confirm = Mock(side_effect=[True, False, True, True, True])
    monkeypatch.setattr(oracle, "launch", launch)
    monkeypatch.setattr(approval, "confirm_action", confirm)
    choice = {"tool": "codex", "model": "gpt-6.2-sol", "effort": "high"}
    request = {"action": "oracle-launch", "choice": choice}
    with CockpitServer(".", offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        initial = tab.post("/api/settings", json={"action": "oracle"}).raise_for_status().json()
        assert (
            initial["repo"] == "demo" and "high" in initial["settings"]["tools"]["codex"]["efforts"]
        )
        for extra in ({"repo": "other"}, {"approved": True}, {"path": "/tmp"}, {"prompt": "go"}):
            assert tab.post("/api/settings", json=request | extra).status_code == 400
        manual = tab.post("/api/settings", json=request).raise_for_status().json()
        assert shlex.split(manual["command"])[-2:] == ["--repo", "demo"]
        ui.operator = Queue(maxsize=1)
        save = tab.post("/api/settings", json={"action": "oracle-save", "choice": choice}).json()
        assert not oracle.settings().default
        assert "Saved" in finish(ui, tab, save)["message"]
        saved = oracle.settings().default
        assert saved and saved.model_dump() == choice
        assert not (project / ".wade.yml").exists()
        for expected in ("Cancelled", "ended"):
            pending = tab.post("/api/settings", json=request).json()
            launch.assert_not_called()
            assert expected in finish(ui, tab, pending)["message"]
        launch.assert_called_once_with(saved, "demo")
        for interruption in (130, KeyboardInterrupt):
            launch.side_effect = [interruption]
            interrupted = tab.post("/api/settings", json=request).json()
            assert "still running" in finish(ui, tab, interrupted)["message"]
        refresh(tab)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        assert tab.post("/api/settings", json=request).status_code == 400
        assert confirm.call_count == 5


def test_new_checkout_from_preview_to_personal_registration(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    config = project / ".wade.yml"
    prompt = Mock(side_effect=[False, True])
    monkeypatch.setattr(project_setup, "confirm_action", prompt)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        ui.operator = Queue(maxsize=1)
        refresh(tab)
        projects = settings(tab, "projects")["projects"]
        assert len(projects) == 1 and projects[0]["key"] == "."
        response = settings(tab, "inspect")
        initial = response["config"]
        assert not response["confirmed"] and not initial["existing"]
        assert response["defaults"]["by_complexity"]["easy"] == "quick-fix"
        assert any(t["tool"] == "codex" and t["installed"] for t in initial["tools"])
        change = {
            "project": {"base_branch": "integration"},
            "ai": {"default_tool": "claude"},
            "provider": {"name": "markdown", "settings": {"path": "team.md"}},
            "models": {"claude": {"complex": {"model": "sonnet", "effort": "high"}}},
            "recipes": {
                "by_complexity": {"easy": "tiny"},
                "definitions": {"tiny": {"implementation_review": {"max_rounds": 1}}},
            },
        }
        preview = settings(tab, "preview", revision=initial["revision"], patch=change)
        assert "+  base_branch: integration" in preview["diff"] and not config.exists()
        first = settings(tab, "apply", key=preview["id"])
        assert not config.exists()
        prompt.assert_not_called()
        assert "Cancelled" in finish(ui, tab, first)["message"] and not config.exists()
        second = settings(tab, "apply", key=preview["id"])
        assert finish(ui, tab, second)["refresh"]
        assert prompt.call_count == 2
        saved = project_setup.check_local(project)
        assert saved.ai.default_tool == "claude" and saved.project.base_branch == "integration"
        assert saved.provider.settings == {"path": "team.md"}
        assert saved.recipes.by_complexity["easy"] == "tiny"
        assert saved.models["claude"]["complex"].effort == "high"
        # The user edited the displayed project default, leaving other tiers alone.
        assert (
            saved.models["codex"]["medium"].model
            == initial["settings"]["models"]["codex"]["medium"]["model"]
        )
        assert list(saved.models["claude"]) == ["complex"]
        assert not personal.registry().projects
        loaded = settings(tab, "inspect")
        assert loaded["confirmed"]
        register = settings(
            tab, "register", alias="demo", hooks=True, revision=loaded["config"]["revision"]
        )
        assert not personal.registry().projects
        assert finish(ui, tab, register)["refresh"]
        assert personal.by_alias("demo").hooks
        assert settings(tab, "projects")["projects"][0]["key"] == "demo"
        assert (
            tab.post("/api/settings", json={"project": ".", "action": "inspect"}).status_code == 400
        )
        assert not git("diff", "--cached", "--name-only")


def test_fresh_preview_rechecks_the_setup_shown_in_settings(project: Path) -> None:
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        editor = settings(tab, "inspect")["config"]
        assert editor["settings"]["provider"]["name"] == "github"
        (project / "ISSUES.md").write_text("# Issues")
        response = tab.post(
            "/api/settings",
            json={
                "action": "preview",
                "project": ".",
                "revision": editor["revision"],
                "patch": {"project": {"base_branch": "integration"}},
            },
        )
        assert response.status_code == 400 and "changed" in response.json()["message"]
        assert not (project / ".wade.yml").exists()


def test_existing_file_and_bounded_repository_selection(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = project / ".wade.yml"
    file.write_text("version: 3\n# Team defaults\nprovider: {name: github}\n")
    cli("repo", "add", "--as", "allowed")
    other = project.parent / "different"
    git("clone", "-q", "--local", str(project), str(other))
    monkeypatch.chdir(other)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        initial = settings(tab, "inspect")["config"]
        request = dict(
            action="register",
            project=".",
            alias="allowed",
            revision=initial["revision"],
            hooks=True,
        )
        rejected = tab.post("/api/settings", json=request)
        assert rejected.status_code == 400 and "alias belongs" in rejected.text
        with monkeypatch.context() as fake:
            fake.setattr(
                "wade.services.registration.add", Mock(side_effect=ValueError("PRIVATE PAYLOAD"))
            )
            reply = tab.post("/api/settings", json=request)
            assert reply.status_code == 400 and "PRIVATE" not in reply.text
    cli("repo", "add", "--as", "other")
    with CockpitServer("allowed", offline=True, quota=None) as ui, browser(ui) as tab:
        for asset in ("/settings.js", "/settings.css"):
            page = tab.get(asset)
            assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
            assert ui.token not in page.text
        refresh(tab)
        endpoint = "/api/settings"
        query = {"action": "inspect", "project": "allowed"}
        assert (
            tab.post(endpoint, json=query, headers={"Origin": "https://other.invalid"}).status_code
            == 403
        )
        for target in (".", "other", str(other), "../other"):
            assert tab.post(endpoint, json=dict(query, project=target)).status_code == 400
        assert tab.post(endpoint, json=dict(query, root=str(other))).status_code == 400
        assert [p["key"] for p in settings(tab, "projects")["projects"]] == ["allowed"]
        initial = settings(tab, "inspect", "allowed")
        revision = initial["config"]["revision"]
        assert initial["config"]["existing"] and not initial["confirmed"]
        preview = settings(tab, "preview", "allowed", revision=revision, patch={})
        assert "# Team defaults" in preview["diff"]
        response = settings(tab, "apply", "allowed", key=preview["id"])
        command = shlex.split(response["command"])
        assert command[:4] == ["cd", "--", str(project), "&&"]
        assert command[-3:] == ["config", "apply", preview["id"]]
        assert not response["running"] and not ui.results
        before = file.stat().st_ino
        ui.operator = Queue(maxsize=1)
        monkeypatch.setattr(project_setup, "confirm_action", lambda *_: True)
        pending = settings(tab, "apply", "allowed", key=preview["id"])
        assert finish(ui, tab, pending)["refresh"]
        assert file.stat().st_ino == before
        assert project_setup.confirmed_settings(*checkout_locations(project)) is not None
        large = dict(
            action="preview",
            project="allowed",
            revision=revision,
            patch={"checks": {"code": ["true # " + "a" * 5000]}},
        )
        assert tab.post(endpoint, json=large).status_code == 200
        assert tab.post(endpoint, content=b"x" * 65537).status_code == 400
        assert tab.post("/api/action", content=b"x" * 4097).status_code == 400
        file.write_text("version: 3\n# Edited elsewhere\n")
        stale = tab.post(endpoint, json=large)
        assert stale.status_code == 400 and "changed" in stale.json()["message"]
        assert "Edited elsewhere" in file.read_text()


def test_clickup_browsing_is_explicit_and_keeps_credentials_out_of_the_page(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLICKUP_API_TOKEN", "SECRET FOR THE TEST")
    get = Mock(
        return_value={"teams": [{"name": "Acme", "id": "001", "token": "SECRET FOR THE TEST"}]}
    )
    monkeypatch.setattr(HTTPClient, "get", get)
    for offline in (True, False):
        with CockpitServer(None, offline=offline, quota=None) as ui, browser(ui) as tab:
            refresh(tab)
            settings(tab, "inspect")
            get.assert_not_called()
            body = {"action": "clickup", "project": ".", "query": {}}
            invalid = dict(body, query={"token_env": "SOMETHING_ELSE"})
            assert tab.post("/api/settings", json=invalid).status_code == 400
            response = tab.post("/api/settings", json=body)
            assert "SECRET FOR THE TEST" not in response.text
            if offline:
                assert response.status_code == 400
                get.assert_not_called()
            else:
                assert response.json()["items"] == [{"id": "001", "name": "Acme"}]
                get.assert_called_once()


def test_existing_personal_connection_can_return_to_project_settings(project: Path) -> None:
    test_daily.connect("--no-hooks")
    (project / ".wade.yml").write_text("version: 3\nprovider: {name: markdown}\n")
    assert "Choose either" in cli(
        "repo", "add", "--use-project-tracker", "--provider", "github", ok=False
    )
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        assert settings(tab, "projects")["projects"][0]["personal_tracker"] == "clickup"
        revision = settings(tab, "inspect", "client")["config"]["revision"]
        params = dict(alias="client", hooks=True, revision=revision, use_project_tracker=True)
        response = settings(tab, "register", "client", **params)
        assert "--hooks" in response["command"] and "--use-project-tracker" in response["command"]
        assert personal.by_alias("client").provider
        ui.operator = Queue(maxsize=1)
        request = settings(tab, "register", "client", **params)
        assert finish(ui, tab, request)["refresh"]
        record = personal.by_alias("client")
        assert record.hooks and record.provider is None
        assert personal.tracker(record).name == "markdown"
    cli("repo", "add", "--as", "client", "--no-hooks")
    assert not personal.by_alias("client").hooks
    cli("repo", "add", "--as", "client", "--hooks")
    assert personal.by_alias("client").hooks


def test_discover_and_correct_existing_github_cards(board: test_board_status.Board) -> None:
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        items = refresh(tab)
        board_settings = {"owner": "acme", "kind": "organization", "number": 7}
        result = settings(tab, "board", "client", board=board_settings)
        assert [r["name"] for r in result["items"]] == list(test_board_status.OPTIONS.values())
        click = {"id": items["move"], "action": "choices"}
        assert tab.post("/api/action", json={"id": items["move"]}).status_code == 400
        options = tab.post("/api/status", json=click).json()["options"]
        assert "Building" in options and "Done" not in options and not board.writes
        assert (
            tab.post("/api/status", json=dict(click, action="move", status="Done")).status_code
            == 400
        )
        assert not board.writes
        move = dict(click, action="move", status="Building")
        board.card["value"]["optionId"] = "review"
        refused = tab.post("/api/status", json=move)
        assert refused.status_code == 400 and "Refresh before moving" in refused.text
        assert not board.writes
        move["id"] = refresh(tab)["move"]
        assert tab.post("/api/status", json=move).json()["refresh"]
        assert tab.post("/api/status", json=move).status_code == 409
        assert board.writes == ["build"]
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui) as tab:
        assert "move" not in refresh(tab)
        assert tab.post("/api/status", json=move).status_code == 400


@pytest.mark.parametrize("action", ["snooze", "dismiss", "apply"])
def test_suggested_status_in_the_same_view(
    project: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    raw = test_cockpit_actions.client(project, monkeypatch)("/api/v2/task/86Ab", timeout=1)
    cli("link", "PAY-142")
    write = Mock(side_effect=lambda path, *, json: raw["status"].update(json))
    monkeypatch.setattr(HTTPClient, "put", write)
    prompt = Mock(side_effect=AssertionError("Status is the only requested action"))
    monkeypatch.setattr(approval, "confirm_action", prompt)
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        ids = refresh(tab)
        click = {"id": ids["status"], "action": action}
        assert tab.post("/api/status", json=dict(click, status="Done")).status_code == 400
        assert tab.post("/api/status", json=dict(click, id=ids["start"])).status_code == 400
        (project / "new-file.md").write_text("Work continued while Today was open")
        response = tab.post("/api/status", json=click)
        assert response.status_code == 200 and response.json()["refresh"]
        assert write.call_count == (1 if action == "apply" else 0)
        prompt.assert_not_called()
        assert "status" not in refresh(tab)
        assert tab.post("/api/status", json=click).status_code == 400


def test_apply_an_approved_move_consumes_the_event_and_rechecks_the_pr(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task, _, write = test_status_rules.prepare(project, monkeypatch)
    cli("link", "PAY-142")
    github(monkeypatch, [pull()])
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        old = refresh(tab)["status"]
        github(monkeypatch, [pull(108)])
        click = {"id": old, "action": "apply"}
        rejected = tab.post("/api/status", json=click)
        assert rejected.status_code == 200
        assert rejected.json()["message"].startswith("No automatic move pending")
        write.assert_not_called()
        github(monkeypatch, [pull()])
        click["id"] = refresh(tab)["status"]
        git("commit", "--allow-empty", "-qm", "Update the same PR")
        github(monkeypatch, [pull()])
        stale = tab.post("/api/status", json=click)
        assert stale.status_code == 400, stale.text
        write.assert_not_called()
        click["id"] = refresh(tab)["status"]
        assert "Verified" in tab.post("/api/status", json=click).json()["message"]
        write.assert_called_once()
        task["status"]["status"] = "Building"
        assert "No automatic" in cli("task", "sync", "86Ab", "--pr", "107")
        write.assert_called_once()

"""Exercise the settings editor and task controls through a real loopback cockpit."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from tests.integration import test_board_status, test_cockpit_actions, test_daily, test_status_rules
from tests.integration.test_cockpit_actions import browser, refresh
from tests.integration.test_daily import cli, git, github, pull
from wade.git.checkout import checkout_locations
from wade.services import approval, job_views, job_worker, jobs, personal, project_setup
from wade.services.cockpit_server import CockpitServer
from wade.ui import prompts
from wade.utils.http import HTTPClient

project = test_daily.project
board = test_board_status.board


def settings(tab: httpx.Client, action: str, target: str = ".", **data: object) -> dict[str, Any]:
    args = {} if action == "projects" else {"project": target}
    response = tab.post("/api/settings", json={"action": action, **args, **data})
    assert response.status_code == 200, response.text
    return response.json()


Answer = Callable[[dict[str, Any], bool], dict[str, Any]]


@pytest.fixture
def finish(monkeypatch: pytest.MonkeyPatch) -> Answer:
    """Run the job the page started, with one answer to whatever it shows."""
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())

    def run(pending: dict[str, Any], approved: bool) -> dict[str, Any]:
        [job] = [job for job in job_views.recent(None).jobs if job.id == pending["job"]]
        assert job.live and job.project == job_views.find(None, job.id).project
        shown = []

        def confirm(question: str, default: bool = False, details: str = "") -> bool:
            current = jobs.current()
            assert current
            shown.append((question, current.facts))
            return approved

        with monkeypatch.context() as fake:
            fake.setattr(prompts, "confirm", confirm)
            job_worker.main(str(job_views.find(None, job.id).common), job.id)
        [(question, facts)] = shown
        ended = job_views.find(None, job.id)
        return {
            "state": ended.state,
            "message": ended.message,
            "question": question,
            "facts": "\n".join(f"{f.label}\n{f.value}" for f in facts),
        }

    return run


def test_read_only_prerequisites_in_offline_settings(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inspect = Mock(return_value=({}, "Only local work available"))
    monkeypatch.setattr("wade.services.prerequisites.inspect", inspect)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        report = settings(tab, "prerequisites", tool="codex")
        inspect.assert_called_once_with(project, ai=AIToolID.CODEX)
        assert "Only local work" in report["summary"] and "offline" in report["summary"]
        request = {"project": ".", "action": "prerequisites", "accounts": True}
        assert tab.post("/api/settings", json=request).status_code == 400
        assert not (project / ".wade.yml").exists() and not personal.registry().projects


def test_new_checkout_from_preview_to_personal_registration(
    project: Path, finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    config = project / ".wade.yml"
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        ui.hosts = True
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
        # A second tab joins the open approval instead of asking twice.
        assert settings(tab, "apply", key=preview["id"])["job"] == first["job"]
        assert not config.exists()
        declined = finish(first, False)
        assert declined["state"] == "stopped" and "Cancelled" in declined["message"]
        assert "base_branch: integration" in declined["facts"] and not config.exists()
        assert finish(settings(tab, "apply", key=preview["id"]), True)["state"] == "done"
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
        result = finish(register, True)
        assert result["state"] == "done" and f"demo · {project} · hooks on" in result["facts"]
        assert personal.by_alias("demo").hooks
        assert personal.by_alias("demo").chat_tasks
        assert settings(tab, "projects")["projects"][0]["key"] == "demo"
        assert (
            tab.post("/api/settings", json={"project": ".", "action": "inspect"}).status_code == 400
        )
        assert not git("diff", "--cached", "--name-only")


def test_guide_requires_an_attended_missing_config(
    project: Path, finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        hint = {"action": "setup_hint"}
        ui.launches = ui.attended = False
        assert "project" not in tab.post("/api/settings", json=hint).json()
        ui.attended = True
        local = tab.post("/api/settings", json=hint).json()
        assert local["project"] == "." and not local["terminal"]
        ui.launches = ui.hosts = True
        offered = tab.post("/api/settings", json=hint).json()
        assert offered["project"] == "." and "codex" in offered["choices"]
        start = {
            "action": "guide",
            "project": ".",
            "revision": offered["revision"],
            "choice": {"tool": "codex"},
        }
        ui.launches = False
        assert tab.post("/api/settings", json=start).status_code == 400
        ui.launches = True
        pending = tab.post("/api/settings", json=start).raise_for_status().json()
        assert not jobs.local(job_views.find(None, pending["job"]).request)
        assert finish(pending, False)["state"] == "stopped"
        config = project / ".wade.yml"
        assert not config.exists()
        config.write_text("version: 3\n")
        assert "project" not in tab.post("/api/settings", json=hint).json()
        assert tab.post("/api/settings", json=start).status_code == 400
        assert config.read_text() == "version: 3\n"


def test_only_a_proposal_from_this_setup_session_is_offered(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.models.preferences import Edit
    from wade.services import preferences

    _, common = checkout_locations(project)
    session = "a" * 32
    monkeypatch.setenv(preferences.SETUP_SESSION, session)
    edit = Edit(patch={"ai": {"default_tool": "codex"}})
    draft = preferences.propose(project, edit)
    assert preferences.guided_preview(common, session) == draft.id
    assert preferences.guided_preview(common, "b" * 32) is None
    preferences.propose(project, edit, from_editor=True)
    assert preferences.guided_preview(common, session) is None
    assert not (project / ".wade.yml").exists()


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
    project: Path, finish: Answer, monkeypatch: pytest.MonkeyPatch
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
        ui.hosts = False
        response = settings(tab, "apply", "allowed", key=preview["id"])
        command = shlex.split(response["command"])
        assert command[:4] == ["cd", "--", str(project), "&&"]
        assert command[-3:] == ["config", "apply", preview["id"]]
        assert not response["job"]
        before = file.stat().st_ino
        ui.hosts = True
        pending = settings(tab, "apply", "allowed", key=preview["id"])
        assert finish(pending, True)["state"] == "done"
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


def test_clickup_token_is_only_for_the_requested_lookup(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLICKUP_API_TOKEN", raising=False)
    key = "pk_discovery_test"
    seen = []

    def get(client: HTTPClient, path: str) -> dict[str, Any]:
        seen.append((path, client._client.headers["Authorization"]))
        return {"teams": [{"id": "001", "name": "Acme", "token": key}]}

    monkeypatch.setattr(HTTPClient, "get", get)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        endpoint = "/api/settings"
        body = {"action": "clickup", "project": ".", "query": {}}
        result = tab.post(endpoint, json={**body, "token": key})
        assert result.json()["items"] == [{"id": "001", "name": "Acme"}]
        assert key not in result.text
        for token in (None, "", " ", key + "\n"):
            refused = tab.post(endpoint, json={**body, "token": token})
            assert refused.status_code == 400 and key not in refused.text
        ui.offline = True
        assert tab.post(endpoint, json={**body, "token": key}).status_code == 400
        assert seen == [("/api/v2/team", key)]
        assert key not in str(settings(tab, "inspect")) and key not in test_daily.files()


def test_existing_personal_connection_can_return_to_project_settings(
    project: Path, finish: Answer
) -> None:
    test_daily.connect("--no-hooks")
    (project / ".wade.yml").write_text("version: 3\nprovider: {name: markdown}\n")
    assert "Choose either" in cli(
        "repo", "add", "--use-project-tracker", "--provider", "github", ok=False
    )
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        assert settings(tab, "projects")["projects"][0]["personal_tracker"] == "clickup"
        revision = settings(tab, "inspect", "client")["config"]["revision"]
        params = dict(
            alias="client",
            hooks=True,
            chat_tasks=False,
            revision=revision,
            use_project_tracker=True,
        )
        ui.hosts = False
        response = settings(tab, "register", "client", **params)
        assert "--hooks" in response["command"] and "--use-project-tracker" in response["command"]
        assert "--no-chat-tasks" in response["command"]
        assert personal.by_alias("client").provider
        ui.hosts = True
        assert finish(settings(tab, "register", "client", **params), True)["state"] == "done"
        record = personal.by_alias("client")
        assert record.hooks and record.provider is None
        assert not record.chat_tasks
        assert not settings(tab, "projects")["projects"][0]["chat_tasks"]
        assert personal.tracker(record).name == "markdown"
    cli("repo", "add", "--as", "client", "--no-hooks")
    assert not personal.by_alias("client").hooks
    assert not personal.by_alias("client").chat_tasks
    cli("repo", "add", "--as", "client", "--hooks", "--chat-tasks")
    assert personal.by_alias("client").hooks
    assert personal.by_alias("client").chat_tasks
    cli("repo", "add", "--no-chat-tasks")
    assert personal.by_alias("client").hooks and not personal.by_alias("client").chat_tasks


def test_browse_tasks_uses_visible_github_cards_and_milestones(
    board: test_board_status.Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from subprocess import CompletedProcess

    issue = {
        "number": 42,
        "title": "Retry checkout",
        "state": "OPEN",
        "url": test_board_status.ISSUE["url"],
        "labels": [{"name": "priority:high"}],
        "milestone": {"dueOn": "2030-12-03T00:00:00Z"},
    }
    read = Mock(return_value=CompletedProcess([], 0, json.dumps([issue])))
    monkeypatch.setattr("wade.providers.github.run", read)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        mark = settings(tab, "projects")["projects"][0]["mark"]
        body = {"action": "list", "project": "client", "mark": mark, "purpose": "browse"}
        reply = tab.post("/api/tasks", json=body).raise_for_status().json()
        [row] = reply["tasks"]
        assert row["priority"] == "High" and row["due"] == "2030-12-03"
        assert row["status"] == "Todo" and row["state"] == "open"
        assert "milestone" in read.call_args.args[0][-1]
        board.denied = True
        reply = tab.post("/api/tasks", json=body).raise_for_status().json()
        assert reply["board_unavailable"] and reply["tasks"][0]["status"] == "Open"
        assert not board.writes


def test_browse_ownership_uses_the_tracker_viewer_without_exposing_accounts(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from subprocess import CompletedProcess

    git("remote", "add", "origin", test_daily.ORIGIN)
    (project / ".wade.yml").write_text("version: 3\nprovider: {name: github}\n")
    git("add", ".wade.yml")
    git("commit", "-qm", "Configure GitHub")
    github(monkeypatch, [])
    cli("repo", "add", "--as", "client")
    account = {"login": "Some-Developer"}
    issues = [
        {"number": 1, "author": account, "assignees": [{"login": "another"}, account]},
        {"number": 2, "author": {"login": "another"}, "assignees": []},
        {"number": 3, "author": account},
        {"number": 4, "assignees": [{"login": "another"}]},
    ]
    for item in issues:
        item["url"] = test_daily.ORIGIN + "/issues/" + str(item["number"])
    signed_in = True

    def read(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        if args[1] == "api":
            assert args[2:] == ["--hostname", "github.com", "user", "--jq", ".login"]
            if not signed_in:
                raise TimeoutError("private failure")
            return CompletedProcess(args, 0, "some-developer\n")
        assert args[1:3] == ["issue", "list"]
        if "subIssuesSummary" in args[-1]:
            return CompletedProcess(args, 1, "")  # The older gh fallback needs owners too.
        assert "author,assignees" in args[-1]
        return CompletedProcess(args, 0, json.dumps(issues))

    run = Mock(side_effect=read)
    monkeypatch.setattr("wade.providers.github.run", run)
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        mark = tab.post("/api/today").raise_for_status().json()["marks"]["client"]
        body = {"action": "list", "project": "client", "mark": mark, "purpose": "browse"}
        response = tab.post("/api/tasks", json=body).raise_for_status()
        assert "developer" not in response.text.lower() and "another" not in response.text
        assert run.call_count == 3
        assert response.json()["ownership_filter"] == "mine"
        one, two, three, four = [row["ownership"] for row in response.json()["tasks"]]
        assert one == {"assigned_to_me": True, "created_by_me": True, "unassigned": False}
        assert two == {"assigned_to_me": False, "created_by_me": False, "unassigned": True}
        assert three["unassigned"] is None and three["created_by_me"] is True
        assert four["assigned_to_me"] is False and four["unassigned"] is False
        signed_in = False
        response = tab.post("/api/tasks", json=body).raise_for_status()
        assert "private failure" not in response.text
        one, two, three, four = [row["ownership"] for row in response.json()["tasks"]]
        assert one["assigned_to_me"] is None and one["created_by_me"] is None
        assert two["unassigned"] is True and three["unassigned"] is None
        invalid = {"action": "ownership", "ownership": "admin"}
        assert tab.post("/api/tasks", json=invalid).status_code == 400
        assert not (Path.home() / ".wade/personal/task-filters.json").exists()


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
        again = tab.post("/api/status", json=move)
        assert again.status_code == 200 and "Already Building" in again.text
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

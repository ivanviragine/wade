"""The page opens ordinary, checkout-aware Ask sessions."""

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from playwright.sync_api import expect

from tests.browser.test_workflow import work_through
from tests.integration import test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_jobs import Page as Api
from wade.services.cockpit_server import CockpitServer
from wade.utils.http import HTTPClient

project = test_daily.project


def _roadmap(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "tasks.md").write_text("## #007 Create the roadmap\n\n## #008 Fresh task\n")
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: markdown, settings: {path: tasks.md}}\n"
    )
    test_daily.git("add", ".wade.yml", "tasks.md")
    test_daily.git("commit", "-qm", "Configure task tracker")
    test_daily.cli("repo", "add", "--as", "demo")
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))


@pytest.mark.parametrize("parked", [True, False])
def test_linked_task_opens_the_same_worktree_for_ask(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch, parked: bool
) -> None:
    _roadmap(project, monkeypatch)
    monkeypatch.setattr(
        AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE, AIToolID.CODEX])
    )
    test_daily.git("switch", "-qc", "feature/V6")
    test_daily.cli("link", "007")
    (project / "roadmap.md").write_text("specific implementation detail\n")
    if parked:
        test_daily.cli("park")
    status = "Parked" if parked else "In progress"
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui):
        ui.attended = True
        with tab(ui) as web:
            view = web.locator("#view")
            web.get_by_role("button", name="Tasks", exact=True).click()
            row = view.locator(".work", has_text="Create the roadmap")
            expect(view).to_contain_text("Markdown tasks have no ownership information")
            expect(row).to_contain_text(status)
            row.click()
            expect(view.get_by_role("heading", name=status, exact=True)).to_be_visible()
            expect(view).to_contain_text("feature/V6")
            expect(view).not_to_contain_text("Ready to start")
            view.get_by_role("button", name="Open in Today").click()
            expect(view).to_contain_text("feature/V6")
            expect(view).not_to_contain_text("Ready to start")
            web.get_by_role("button", name="Ask WADE").click()
            chat = web.locator("#chat")
            expect(chat.locator("#chat-context")).to_contain_text("feature/V6")
            expect(chat.locator("#chat-context")).to_contain_text("uncommitted")
            chat.get_by_role("button", name="Remove Branch").click()
            expect(chat.locator("#chat-context")).not_to_contain_text("Branch ·")
            chat.get_by_label("Chat assistant").select_option("codex")
            expect(chat.locator("#chat-tool-icon")).to_have_attribute("aria-label", "Codex")
            ui.hosts = ui.launches = False
            chat.get_by_label("Message WADE").fill("Explain this work")
            chat.get_by_role("button", name="Start terminal").click()
            expect(chat.locator("#chat-status")).to_contain_text("--worktree")
            expect(chat.locator("#chat-status")).to_contain_text("Explain this work")
            expect(chat.locator("#chat-status")).to_contain_text("--context")
            expect(chat.locator("#chat-status")).not_to_contain_text("feature/V6")


def test_ask_uses_only_the_selected_branch_of_a_shared_task(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _roadmap(project, monkeypatch)
    for branch in ("V5", "V6"):
        root = project.parent / branch
        test_daily.git("worktree", "add", "-qb", branch, str(root))
        monkeypatch.chdir(root)
        test_daily.cli("link", "007")
        (root / "roadmap.md").write_text(f"implementation for {branch}\n")
        test_daily.cli("park")
    monkeypatch.chdir(project)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        web.locator(".work", has_text="Create the roadmap").click()
        web.get_by_role("button", name="Ask WADE").click()
        chat = web.locator("#chat")
        picker = chat.get_by_label("Worktree")
        expect(picker).to_have_value("")
        start = chat.get_by_role("button", name="Start terminal")
        expect(start).to_be_disabled()
        picker.select_option(label="demo · V6")
        expect(start).to_be_enabled()
        expect(chat.locator("#chat-context")).to_contain_text("V6")
        expect(chat.locator("#chat-context")).not_to_contain_text("V5")


def test_chat_resizes_from_the_left_and_fits_a_phone(page: Api, tab: Any) -> None:
    with tab(page.server) as web:
        web.get_by_role("button", name="Ask WADE").click()
        chat = web.locator("#chat")
        edge = chat.get_by_role("separator", name="Resize chat")
        # Loading the assistants can move focus to the composer on each open.
        ready = chat.get_by_role("button", name="New chat")
        expect(ready).to_be_enabled()
        expect(chat).to_have_css("width", "680px")
        edge.hover()
        web.mouse.down()
        web.mouse.move(587, 450)
        web.mouse.up()
        expect(chat).to_have_css("width", "780px")
        edge.press("ArrowRight")
        expect(chat).to_have_css("width", "748px")
        edge.press("Escape")
        web.get_by_role("button", name="Ask WADE").click()
        expect(ready).to_be_enabled()
        expect(chat).to_have_css("width", "748px")
        edge.press("Home")
        expect(chat).to_have_css("width", "420px")
        edge.press("End")
        expect(chat).to_have_css("width", "1360px")
        web.set_viewport_size({"width": 375, "height": 760})
        expect(edge).to_be_hidden()
        expect(chat).to_have_css("width", "375px")


def test_new_clickup_task_can_be_left_unassigned(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = test_daily.git
    git("branch", "-M", "main")
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team, list_id: tray}}\n"
    )
    git("add", ".wade.yml")
    git("commit", "-qm", "Configure ClickUp")
    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    test_daily.cli("repo", "add", "--as", "client")
    task = {
        "id": "001",
        "team_id": "team",
        "list": {"id": "tray"},
        "name": "Triage",
        "status": {"status": "Open"},
        "assignees": [],
    }
    reads = {
        "/api/v2/user": {"user": {"id": 1}},
        "/api/v2/list/tray/task": {"tasks": []},
        "/api/v2/team/team/task": {"tasks": []},
        "/api/v2/task/001": task,
    }
    post = Mock(return_value=task)
    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=lambda path, **kw: reads[path]))
    monkeypatch.setattr(HTTPClient, "post", post)

    def visit(ui: CockpitServer) -> None:
        ui.attended = True
        with tab(ui) as web:
            web.get_by_role("button", name="Tasks", exact=True).click()
            web.get_by_role("button", name="New task").click()
            web.get_by_label("Title").fill("Triage")
            web.get_by_label("Leave unassigned").check()
            expect(web.get_by_label("Assignees")).to_be_disabled()
            web.get_by_role("button", name="Create task").click()
            panel = web.locator("#job")
            expect(panel).to_contain_text("Assignees · Unassigned")
            post.assert_not_called()
            panel.get_by_role("button", name="Create", exact=True).click()
            expect(web.locator("#title")).to_have_text("Triage")

    work_through(monkeypatch, visit)
    post.assert_called_once_with(
        "/api/v2/list/tray/task", json={"name": "Triage", "markdown_content": ""}
    )

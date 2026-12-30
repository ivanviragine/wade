"""Ask in place, continue on another page and approve a task without leaving the chat."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from playwright.sync_api import expect

from tests.browser.test_briefing import show
from tests.browser.test_workflow import work_through
from tests.integration import test_daily, test_delivery_status
from tests.integration.test_ask_chat import reply
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_delivery import Host
from tests.integration.test_jobs import Page as Api
from tests.integration.test_jobs import reload, until
from tests.integration.test_plan_publication import tracker
from wade.models.job import Job
from wade.services import approval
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
def test_linked_task_opens_the_same_worktree_for_read_only_chat(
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
    provenance = api.CliProvenance(tool=AIToolID.CODEX)
    answers = [reply(files=[], answer="I read the roadmap."), reply(answer="Detached.")]
    ask = Mock(
        side_effect=[answer.model_copy(update={"provenance": provenance}) for answer in answers]
    )
    monkeypatch.setattr(api, "ask", ask)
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
            expect(chat.locator("#chat-context")).to_contain_text("Read-only · demo · feature/V6")
            assistant = chat.get_by_label("Chat assistant")
            assistant.select_option("claude")
            expect(chat.get_by_role("img", name="Claude Code").locator("svg")).to_have_attribute(
                "data-tool", "claude"
            )
            assistant.select_option("codex")
            expect(chat.get_by_role("img", name="Codex").locator("svg")).to_have_attribute(
                "data-tool", "codex"
            )
            entry = chat.get_by_label("Message WADE")
            entry.fill("What's in this worktree?")
            entry.press("Enter")
            expect(chat).to_contain_text("I read the roadmap.")
            attribution = chat.locator(".chat-reply .ai-tool-icon")
            expect(attribution).to_have_attribute("data-tool", "codex")
            chat.get_by_label("Remove page context").click()
            entry.fill("What is next?")
            entry.press("Enter")
            expect(chat).to_contain_text("Detached.")
            chat.get_by_role("button", name="Close chat").click()
            web.get_by_role("button", name="Tasks", exact=True).click()
            view.locator(".work", has_text="Fresh task").click()
            expect(view).to_contain_text("Ready to start")
    assert "specific implementation detail" in ask.call_args_list[0].args[0].prompt
    assert "specific implementation detail" not in ask.call_args.args[0].prompt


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
    ask = Mock(
        side_effect=[reply(answer="No branch selected."), reply(files=[], answer="Read V6.")]
    )
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui):
        ui.attended = True
        with tab(ui) as web:
            web.locator(".work", has_text="Create the roadmap").click()
            web.get_by_role("button", name="Ask WADE").click()
            chat = web.locator("#chat")
            picker = chat.get_by_label("Read-only worktree")
            expect(picker).to_have_value("")
            starter = chat.get_by_role("button", name="Draft task from changes")
            expect(starter).to_be_hidden()
            picker.select_option(label="demo · V6")
            expect(starter).to_be_visible()
            picker.select_option("")
            expect(starter).to_be_hidden()
            entry = chat.get_by_label("Message WADE")
            entry.fill("Which branches are linked?")
            entry.press("Enter")
            expect(chat).to_contain_text("No branch selected.")
            picker.select_option(label="demo · V6")
            chat.get_by_role("button", name="Close chat").click()
            web.get_by_role("button", name="Ask WADE").click()
            expect(picker.locator("option:checked")).to_have_text("demo · V6")
            entry.fill("Explain this branch")
            entry.press("Enter")
            expect(chat).to_contain_text("Read V6.")
    assert "implementation for" not in ask.call_args_list[0].args[0].prompt
    assert "implementation for V6" in ask.call_args.args[0].prompt
    assert "implementation for V5" not in ask.call_args.args[0].prompt


def test_ask_offers_both_repositories_for_one_shared_task(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git, cli = test_daily.git, test_daily.cli
    git("branch", "-M", "main")
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: workspace, list_id: list}}\n"
    )
    git("add", ".wade.yml")
    git("commit", "-qm", "Set up the shared task tracker")
    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    git("remote", "add", "origin", test_daily.ORIGIN)
    daily_read = test_daily.clickup(monkeypatch)

    def read(path: str, **kwargs: Any) -> dict[str, Any]:
        if path == "/api/v2/team/workspace/task":
            return daily_read("/api/v2/list/list/task", timeout=10)
        if path == "/api/v2/task/86Ab":
            return daily_read(path, timeout=10)
        return daily_read(path, **kwargs)

    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=read))
    test_daily.github(monkeypatch, [])
    test_daily.connect()
    second = project.parent / "second"
    git("clone", "-q", str(project), str(second))
    git("-C", str(second), "remote", "set-url", "origin", "https://github.com/acme/two")
    tracker = ("--provider", "clickup", "--team-id", "workspace", "--list-id", "list")
    cli("repo", "add", str(second), "--as", "second", *tracker, "--token-env", "CLIENT_CLICKUP")
    for root, branch in ((project, "first-side"), (second, "other-side")):
        monkeypatch.chdir(root)
        git("switch", "-qc", branch)
        cli("link", "PAY-142")
        (root / "new.txt").write_text(f"change from {branch}\n")
        if root == second:
            cli("park")
    monkeypatch.chdir(project)
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    ask = Mock(return_value=reply(files=[], answer="Read the other side."))
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui):
        ui.attended = True
        with tab(ui) as web:
            web.locator(".queue .work").filter(has_text="Retry checkout").click()
            web.get_by_role("button", name="Ask WADE").click()
            chat = web.locator("#chat")
            picker = chat.get_by_label("Read-only worktree")
            expect(picker).to_have_value("")
            expect(picker).to_contain_text("client · first-side")
            picker.select_option(label="second · other-side")
            expect(chat.locator("#chat-context")).to_contain_text("Read-only")
            entry = chat.get_by_label("Message WADE")
            entry.fill("What changed here?")
            entry.press("Enter")
            expect(chat).to_contain_text("Read the other side.")
            chat.get_by_role("button", name="Close chat").click()
            show(web, "client")
            web.evaluate("location.hash = '/task/second/86Ab'")
            view = web.locator("#view")
            expect(view.get_by_role("heading", name="Parked", exact=True)).to_be_visible()
            expect(view).to_contain_text("other-side")
            expect(view).not_to_contain_text("first-side")
            expect(view).not_to_contain_text("Ready to start")
            view.get_by_role("button", name="Open in Today").click()
            expect(view).to_contain_text("other-side")
            expect(view).not_to_contain_text("first-side")
    prompt = ask.call_args.args[0].prompt
    assert "change from other-side" in prompt and "change from first-side" not in prompt


def test_create_clickup_task_from_unlinked_worktree_changes(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = test_daily.git
    git("branch", "-M", "main")
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team, list_id: tray}}\n"
    )
    git("add", ".wade.yml")
    git("commit", "-qm", "Set up the project tracker")
    monkeypatch.setenv("CLICKUP_API_TOKEN", "dummy")
    monkeypatch.setattr(approval, "under_agent", lambda: False)
    test_daily.cli("repo", "add", "--as", "client")
    tree = project.parent / "faq"
    git("worktree", "add", "-qb", "feature/faq-flow", str(tree))
    (tree / "README.md").write_text("Search answers by topic.\n")
    (tree / "faq.py").write_text("def by_topic(topic): return answers[topic]\n")
    before = git("-C", str(tree), "status", "--porcelain")
    title = "Search FAQ answers by topic"
    body = "FAQ answers can now be looked up by topic."
    task = {
        "id": "86Ab",
        "team_id": "team",
        "list": {"id": "tray"},
        "name": title,
        "markdown_description": body,
        "status": {"status": "Open"},
        "assignees": [{"id": 1}, {"id": 42}],
    }
    put = Mock(side_effect=lambda *a, **kw: task.update(assignees=[{"id": 42}, {"id": 99}]))
    monkeypatch.setattr(HTTPClient, "put", put)
    post = Mock(return_value=task)
    reads = {
        "/api/v2/user": {"user": {"id": 1}},
        "/api/v2/list/tray/task": {"tasks": []},
        "/api/v2/team/team/task": {"tasks": []},
        "/api/v2/task/86Ab": task,
    }
    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=lambda path, **kw: reads[path]))
    monkeypatch.setattr(HTTPClient, "post", post)
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    ask = Mock(
        return_value=reply(
            files=[],
            answer="Review this task.\n\n" + "Details about the work.\n\n" * 20,
            draft={"project": "client", "title": title, "body": body, "labels": []},
        )
    )
    monkeypatch.setattr(api, "ask", ask)

    def visit(ui: CockpitServer) -> None:
        ui.attended = True
        with tab(ui) as web:
            web.locator(".work", has_text="Uncommitted changes without a task").click()
            web.get_by_role("button", name="Ask WADE").click()
            chat = web.locator("#chat")
            expect(chat.locator("#chat-context")).to_contain_text("feature/faq-flow")
            chat.get_by_role("button", name="Draft task from changes").click()
            entry = chat.get_by_label("Message WADE")
            assert "work already done in this worktree" in entry.input_value()
            ask.assert_not_called()
            entry.press("Enter")
            card = chat.locator("#chat-draft")
            expect(card).to_contain_text(body)
            card.get_by_label("Assignees").fill("me, 42")
            review = card.get_by_role("button", name="Review task")
            expect(review).to_be_in_viewport()
            review.click()
            expect(card.locator("dl")).to_contain_text("ClickUp list tray")
            expect(card.locator("dl")).to_contain_text(body)
            expect(card).to_contain_text("Assignees · 1, 42")
            post.assert_not_called()
            card.get_by_role("button", name="Create", exact=True).click()
            expect(chat.get_by_role("button", name="Open task")).to_be_visible()
            expect(chat).to_contain_text("86Ab")
            chat.get_by_role("button", name="Open task").click()
            web.get_by_text("Change assignees", exact=True).click()
            web.get_by_label("Add assignees").fill("99")
            web.get_by_label("Remove assignees").fill("me")
            web.get_by_role("button", name="Review changes").click()
            panel = web.locator("#job")
            expect(panel).to_contain_text("1, 42 → 42, 99")
            put.assert_not_called()
            panel.get_by_role("button", name="Update", exact=True).click()
            expect(web.locator("#toast")).to_contain_text("Updated assignees for 86Ab")

    work_through(monkeypatch, visit)
    prompt = ask.call_args.args[0].prompt
    assert "+Search answers by topic." in prompt and "return answers[topic]" in prompt
    post.assert_called_once_with(
        "/api/v2/list/tray/task",
        json={"name": title, "markdown_content": body, "assignees": [1, 42]},
    )
    put.assert_called_once_with("/api/v2/task/86Ab", json={"assignees": {"add": [99], "rem": [1]}})
    assert git("-C", str(tree), "status", "--porcelain") == before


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


def test_chat_revises_a_task_across_pages_and_submits_once(
    host: Host,
    page: Api,
    tab: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = {
        "project": "client",
        "title": "Language resets when the theme changes",
        "body": "Keep the chosen language when switching themes.",
        "labels": ["bug"],
    }
    revised = {
        **draft,
        "body": "1. Select Portuguese.\n2. Change the theme.\n\nExpected: Keep Portuguese.",
    }
    ask = Mock(
        side_effect=[
            reply(answer="Here's the draft for your review.", draft=draft),
            reply(answer="Added the reproduction steps.", draft=revised),
        ]
    )
    monkeypatch.setattr(api, "ask", ask)

    chosen: list[str] = []

    def visit(ui: CockpitServer) -> None:
        ui.attended = True
        with tab(ui) as web:
            chat = web.locator("#chat")
            web.get_by_role("button", name="Settings", exact=True).click()
            web.get_by_role("button", name="AI & models").click()
            web.get_by_role("button", name="Ask WADE").click()
            expect(chat.locator("#chat-context")).to_contain_text("AI & models")
            # The chat offers the same model list as the other pages.
            assistant = AIToolID(chat.get_by_label("Chat assistant").input_value())
            chat.get_by_label("Chat model and effort").click()
            model = chat.get_by_label("Chat model", exact=True)
            offered = AbstractAITool.get(assistant).get_models()
            expect(model.locator("option")).to_have_count(len(offered) + 2)
            model.select_option(offered[-1].id)
            chosen.append(offered[-1].id)
            chat.get_by_label("Chat model and effort").click()
            entry = chat.get_by_label("Message WADE")
            entry.fill("File a bug in client. Switching themes resets my language to English.")
            entry.press("Enter")
            card = chat.locator("#chat-draft")
            expect(card).to_contain_text("Language resets")
            assert len(tracker(host).list_tasks()) == 2
            web.emulate_media(color_scheme="dark")
            card.get_by_role("button", name="Edit").click()
            card.get_by_label("Description").fill("Keep my language. I use Portuguese.")
            entry.fill("Add steps to reproduce.")
            entry.press("Escape")
            expect(chat).to_be_hidden()
            web.get_by_role("button", name="Tasks", exact=True).click()
            web.locator("#view").get_by_role("button", name="New task").click()
            form_title = web.locator("#view").get_by_label("Title")
            form_title.fill("Unrelated work")
            web.keyboard.press("Control+k")
            expect(entry).to_have_value("Add steps to reproduce.")
            entry.press("Enter")
            expect(card).to_contain_text("Select Portuguese")
            web.set_viewport_size({"width": 375, "height": 760})
            assert chat.evaluate("d => d.scrollWidth <= d.clientWidth")
            card.get_by_role("button", name="Review task").click()
            expect(card.locator("dl")).to_contain_text("Markdown")
            card.get_by_role("button", name="No", exact=True).click()
            expect(card).to_contain_text("No tracker changes")
            assert len(tracker(host).list_tasks()) == 2
            card.get_by_role("button", name="Review task").click()
            card.get_by_role("button", name="Create", exact=True).click()
            expect(chat.get_by_role("button", name="Open task")).to_be_visible()
            expect(card).to_be_hidden()
            chat.get_by_role("button", name="Close chat").click()
            expect(form_title).to_have_value("Unrelated work")

    work_through(monkeypatch, visit)
    assert ask.call_count == 2
    assert ask.call_args.args[0].backend.model == chosen[0]
    assert "AI & models" in ask.call_args_list[0].args[0].prompt
    assert "I use Portuguese" in ask.call_args.args[0].prompt
    assert "Unrelated work" not in ask.call_args.args[0].prompt
    tasks = tracker(host).list_tasks()
    assert len(tasks) == 3 and any(
        t.title == draft["title"] and t.body == revised["body"] for t in tasks
    )


def test_public_wade_report_is_a_deliberate_handoff_and_works_without_a_model(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from urllib.parse import parse_qs, urlparse

    from wade import __version__

    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: []))
    with tab(page.server) as web:
        web.evaluate("window.open = url => { window.openedDraft = url; }")
        web.get_by_role("button", name="Ask WADE").click()
        chat = web.locator("#chat")
        expect(chat).to_contain_text("Install Claude Code or Codex")
        chat.get_by_role("button", name="New task").click()
        card = chat.locator("#chat-draft")
        card.get_by_label("Title").fill("Selection disappears & the form resets")
        card.get_by_label("Description").fill("Step 1\nUnexpected #reset")
        card.get_by_label("Destination").select_option("@wade")
        expect(card).to_contain_text("Remove private details")
        assert web.evaluate("!window.openedDraft")
        card.get_by_role("button", name="Open GitHub draft").click()
        destination = urlparse(web.evaluate("window.openedDraft"))
        assert destination.netloc == "github.com"
        assert destination.path == "/ivanviragine/wade/issues/new"
        assert parse_qs(destination.query) == {
            "title": ["Selection disappears & the form resets"],
            "version": [__version__],
            "template": ["bug_report.yml"],
            "reproduce": ["Step 1\nUnexpected #reset"],
        }
        assert len(tracker(host).list_tasks()) == 2
        card.get_by_role("button", name="Discard").click()
        expect(card).to_be_hidden()


def test_an_unanswered_job_and_a_hand_picked_destination_survive_a_chat(
    host: Host, start: Callable[[str], Job], tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.github_view(host, monkeypatch)
    asking = start("ask")
    before = until(lambda: reload(asking).question)
    # Simulate a suggestion which inadvertently picks the repository on screen.
    ask = Mock(
        return_value=reply(
            draft={
                "project": "client",
                "title": "The button flickers",
                "body": "When I hover.",
                "labels": [],
            }
        )
    )
    monkeypatch.setattr(api, "ask", ask)
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        ui.attended = True
        web.locator("#running button").first.click()
        panel = web.locator("#job")
        field = panel.get_by_label("What should it do?")
        field.fill("Unsent job answer")
        panel.get_by_role("button", name="Ask WADE").click()
        chat = web.locator("#chat")
        expect(chat.locator("#chat-context")).to_contain_text("Start task")
        chat.get_by_role("button", name="New task").click()
        card = chat.locator("#chat-draft")
        card.get_by_label("Destination").select_option("@wade")
        card.get_by_label("Description").fill("Hovering causes flicker.")
        entry = chat.get_by_label("Message WADE")
        entry.fill("Give this a title.")
        entry.press("Enter")
        expect(card).to_contain_text("The button flickers")
        expect(card.get_by_label("Destination")).to_have_value("@wade")
        prompt = ask.call_args.args[0].prompt
        assert "Hovering causes flicker." in prompt and "Unsent job answer" not in prompt
        card.get_by_role("button", name="Discard").click()
        chat.get_by_role("button", name="Close chat").click()
        expect(field).to_have_value("Unsent job answer")
        assert reload(asking).question == before


def test_another_tab_can_stop_a_reply_and_reloading_releases_the_next_turn(
    page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.server.attended = True
    started = threading.Event()
    stopped = threading.Event()

    def wait(request: api.AskRequest, *, cancel: threading.Event) -> api.AskResult:
        started.set()
        assert cancel.wait(30)
        stopped.set()
        return reply()

    monkeypatch.setattr(api, "ask", wait)
    with tab(page.server, refusals=1) as web:
        web.get_by_role("button", name="Ask WADE").click()
        entry = web.get_by_label("Message WADE")
        entry.fill("First tab question")
        entry.press("Enter")
        assert started.wait(5)
        entry.press("Escape")
        other = web.context.new_page()
        other.goto(page.server.url)
        other.get_by_role("button", name="Ask WADE").click()
        second = other.get_by_label("Message WADE")
        second.fill("Second tab question")
        second.press("Enter")
        stop = other.get_by_role("button", name="Stop that reply")
        expect(stop).to_be_visible()
        expect(second).to_have_value("Second tab question")
        assert not stopped.is_set()
        stop.click()
        expect(web.locator("#chat-status")).to_contain_text("Stopped.")
        expect(entry).to_have_value("First tab question")
        assert stopped.is_set()
        started.clear()
        stopped.clear()
        second.press("Enter")
        assert started.wait(5)
        other.on("dialog", lambda dialog: dialog.accept())
        other.reload()
        assert stopped.wait(5)
        monkeypatch.setattr(api, "ask", Mock(return_value=reply(answer="Ready again.")))
        other.get_by_role("button", name="Ask WADE").click()
        second.fill("Can I ask again?")
        second.press("Enter")
        expect(other.locator("#chat-log")).to_contain_text("Ready again.")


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
    monkeypatch.setattr(approval, "under_agent", lambda: False)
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

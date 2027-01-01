"""Choosing work and seeing what a launch does before it starts."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby.ai_tools import account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus
from playwright.sync_api import Route, expect

from tests.browser import test_projects
from tests.browser.test_briefing import show
from tests.browser.test_workflow import work_through
from tests.integration import test_daily, test_delivery_status
from tests.integration.delivery_project import fake_writer
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git, github
from tests.integration.test_delivery import SUBMIT
from wade.services import personal, repo_groups, usage_alerts
from wade.services.cockpit_server import CockpitServer

project = test_daily.project
repos = test_projects.repos


def test_a_start_shows_who_does_what_and_who_is_nearly_out(
    host: Any, page: Any, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.github_view(host, monkeypatch)
    soon = datetime.now(UTC) + timedelta(days=2)
    limit = QuotaWindow(name="weekly", period="weekly", used_percent=97, resets_at=soon)
    account = AccountUsage(status=UsageStatus.AVAILABLE, source="test", windows=[limit])
    reading = Mock(return_value=[(AIToolID.CLAUDE, account)])
    monkeypatch.setattr(account_usage, "read_account_usage", reading)
    fake_writer(host.root, monkeypatch, f"echo ok > fix.py\n{SUBMIT} > ../reply\n")

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Tasks", exact=True).click()
            web.locator(".list .work", has_text="Duplicate retries").click()
            web.get_by_text("Recipe and optional actions").click()
            steps = web.locator(".outline ol > li")
            expect(steps.filter(has_text="Write")).to_contain_text("Claude Code")
            expect(steps.filter(has_text="Merge")).to_contain_text("When you confirm")
            # Nobody chose a level yet, so WADE reads no account and offers to start.
            expect(web.locator(".outline-offer")).to_be_visible()
            assert not reading.called
            usage_alerts.choose(90)
            web.reload()
            web.get_by_text("Recipe and optional actions").click()
            expect(steps.filter(has_text="Write")).to_contain_text("97% used")
            web.get_by_role("button", name="Start task").click()

            question = web.locator("#job .question")
            write = question.locator(".outline ol > li").first
            expect(write).to_contain_text("Write")
            expect(write.locator(".outline-who [data-tool=claude]")).to_have_count(1)
            expect(question).to_contain_text("Not part of this: Plan, Plan review")
            expect(question.locator(".tight")).to_contain_text("Claude Code is at 97%")
            # The whole list is still there for whoever wants every word of it.
            expect(web.locator("#job-facts dl")).to_be_hidden()
            web.get_by_text("Every detail").last.click()
            expect(web.locator("#job-facts dl")).to_contain_text("2 repairs max")
            question.get_by_role("button", name="Start").click()
            expect(web.locator("#job-steps")).to_contain_text("Write")
            expect(web.locator("#job .outline")).to_have_count(0)
            expect(web.locator("#toast")).to_contain_text("Start task · Finished")

    work_through(monkeypatch, visit)


def test_tasks_of_every_repository_and_one_choice_for_all_pages(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    twin = project.parent / "twin"
    git("clone", "-q", str(project), str(twin))
    cli("repo", "add", "--as", "client")
    cli("repo", "add", str(twin), "--as", "twin")
    for folder in (project, twin):
        (folder / "notes.txt").write_text("Loose edits")
    github(monkeypatch, [])
    broken = ["twin"]
    calls: list[str] = []

    def answer(route: Route) -> None:
        asked = json.loads(route.request.post_data or "")
        name = asked["project"]
        calls.append(name)
        if name in broken:
            return route.fulfill(status=400, json={"message": "Sign in to its tracker."})
        row = {"id": "7", "label": "#7", "title": f"Fix the {name}", "state": "open", "labels": []}
        day = "2026-12-25" if name == "twin" else "2026-12-24"
        row |= {"updated": day + "T10:00:00Z", "work": ""}
        listed = {"project": name, "tracker": "Test tasks", "tasks": [row], "more": False}
        return route.fulfill(json=listed)

    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        web.route("**/api/tasks", answer)
        # The first full reading draws the open page again, which would ask every tracker twice.
        expect(web.locator("#fresh")).to_contain_text("Updated")
        places = web.get_by_role("navigation", name="Workspace")
        places.get_by_role("button", name="Tasks").click()
        rows = web.locator(".list .work")
        # One tracker that fails leaves the tasks of the others in place.
        expect(rows).to_have_count(1)
        expect(web.locator("#view")).to_contain_text("twin · Sign in to its tracker.")
        expect(web.get_by_label("Open by ID")).to_have_count(0)
        broken.clear()
        calls.clear()
        web.get_by_role("button", name="Try again").click()
        expect(rows).to_have_count(2)
        assert calls == ["twin"]
        expect(rows.first).to_contain_text("Fix the twin")  # Changed last.

        show(web, "client")
        expect(rows).to_have_count(1)
        expect(rows.locator(".summary")).to_have_text("Fix the client#7")
        expect(rows.locator(".task-status")).to_have_text("Open")
        updated = rows.locator("time")
        expect(updated).to_have_attribute("datetime", "2026-12-24T10:00:00Z")
        expect(updated).to_have_attribute("title", "Dec 24, 2026, " + web.evaluate(CLOCK))
        expect(web.get_by_label("Open by ID")).to_be_visible()
        places.get_by_role("button", name="Usage").click()
        expect(web.locator("#view .stack > section").last).to_contain_text("client")
        expect(web.get_by_role("heading", name="twin")).to_have_count(0)
        places.get_by_role("button", name="Today").click()
        expect(web.locator("#scope")).to_contain_text("client")
        expect(web.locator(".work")).to_have_count(1)
        web.evaluate("location.hash = '#/new-task'")
        expect(web.locator("#view").get_by_label("Repository")).to_have_value("client")


def test_tasks_arrive_independently_and_late_pages_stay_in_their_view(
    repos: None, tab: Any
) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Updated")
        # Hold one response until the developer has started using the other three.
        web.evaluate("""() => {
          const real = window.fetch;
          window.fetch = async (path, options) => {
            if (!path.endsWith("/api/tasks")) return real(path, options);
            const {project, state} = JSON.parse(options.body);
            if (project === "web") await new Promise(resolve => window.release = resolve);
            const row = {id:"007", label:"#007", title: project + " " + state, state, labels:[]};
            return Response.json({project, tracker:"Demo", tasks:[row], more:false});
          };
        }""")
        web.get_by_role("button", name="Tasks", exact=True).click()
        view = web.locator("#view")
        rows = view.locator(".task-line")
        expect(view).to_contain_text("3 of 4 repositories loaded")
        expect(rows).to_have_count(3)
        search = web.get_by_label("Filter this list")
        search.fill("007")
        web.evaluate("window.release()")
        expect(rows).to_have_count(4)
        expect(search).to_be_focused()
        expect(search).to_have_value("007")
        web.get_by_label("Show", exact=True).select_option("closed")
        expect(view).to_contain_text("3 of 4 repositories loaded")
        show(web, "api")
        expect(rows).to_have_count(1)
        web.evaluate("window.release()")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("api open")


def test_find_opens_only_the_matching_visible_pull_request(repos: None, tab: Any) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        test_projects.quiet(web)
        expect(web.locator("#fresh")).to_contain_text("Updated")
        web.keyboard.press("/")
        search = web.get_by_label("Find anything")
        selected = web.locator("#finder [aria-selected=true]")
        for address in (
            "https://example.org/acme/api/pull/17",
            "https://github.com/acme/web/pull/17",
        ):
            search.fill(address)
            expect(selected).to_have_count(0)
        search.fill("https://github.com/acme/api/pull/17/files#diff-abc")
        expect(selected).to_contain_text(test_projects.TITLES["api"])
        search.press("Escape")
        show(web, "web")
        web.keyboard.press("/")
        search.fill("https://github.com/acme/api/pull/17")
        expect(web.locator("#find-note")).to_contain_text("No matching work")
        expect(selected).to_have_count(0)
        search.fill("part/007")
        expect(selected).to_contain_text("Open task part/007")


CLOCK = "new Date('2026-12-24T10:00:00Z').toLocaleTimeString([], {timeStyle: 'short'})"


def test_anything_is_a_few_keys_away(
    host: Any, page: Any, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.github_view(host, monkeypatch)

    def visit(ui: CockpitServer) -> None:
        with tab(ui, refusals=2) as web:
            box, title = web.locator("#finder"), web.get_by_role("heading", level=1)
            # The first full reading draws the open page again, which would ask the tracker twice.
            expect(web.locator("#fresh")).to_contain_text("Updated")
            web.get_by_role("button", name="Settings", exact=True).click()
            expect(title).to_have_text("Settings")
            web.keyboard.press("/")
            web.keyboard.type("duplicate ret")
            option = box.get_by_role("option", selected=True)
            expect(option).to_contain_text("Duplicate retries")
            web.keyboard.press("ArrowDown")
            expect(option).to_contain_text("Ask WADE: duplicate ret")
            web.keyboard.press("ArrowUp")
            web.keyboard.press("Enter")
            expect(title).to_have_text("Duplicate retries")
            expect(box).to_be_hidden()

            # Any task by its exact ID, even one that no list shows.
            web.get_by_role("button", name="Find").click()
            web.keyboard.type("#4242")
            expect(option).to_contain_text("Open task #4242")
            web.get_by_label("Find anything").fill("a/b")
            expect(option).to_contain_text("Open task a/b")
            web.keyboard.press("Enter")
            expect(web).to_have_url(re.compile(r"#/task/client/a%2Fb/[a-f0-9]{8}$"))
            expect(web.locator("#view .gap")).to_be_visible()  # This tracker has no such task.

            # A plan that is gone or excluded never comes back from the last search.
            row = {"id": "a" * 32, "project": "client", "title": "Old plan", "tasks": 0}
            row |= {"state": "ready", "updated": "2026-12-24T10:00:00Z"}
            marks = {"client": repo_groups.mark([personal.by_alias("client")])}
            initial = {"plans": [row], "marks": marks}
            plans: list[dict[str, Any]] = [{"status": 200, "json": initial}]
            web.route("**/api/plans", lambda route: route.fulfill(**plans[-1]))
            web.keyboard.press("/")
            web.keyboard.type("old pl")
            expect(option).to_contain_text("Old plan")
            web.keyboard.press("Escape")
            expect(box).to_be_hidden()
            plans.append({"status": 400, "json": {"message": "Try again."}})
            web.keyboard.press("/")
            expect(web.get_by_label("Find anything")).to_have_value("")
            web.keyboard.type("old pl")
            expect(option).to_contain_text("Ask WADE: old pl")
            expect(box).to_contain_text("Plans unavailable")
            plans.pop()
            box.get_by_role("button", name="Try again").click()
            expect(option).to_contain_text("Old plan")
            expect(web.get_by_label("Find anything")).to_have_value("old pl")
            expect(box).not_to_contain_text("Plans unavailable")
            web.get_by_label("Find anything").fill("unknown plan title")
            expect(box).to_contain_text("No matching work in this view")
            web.get_by_label("Find anything").fill("")
            web.keyboard.type("new ta")
            web.keyboard.press("Enter")
            expect(title).to_have_text("New task")
            # A slash that someone types is only a slash.
            web.get_by_label("Title").fill("")
            web.get_by_label("Title").press("/")
            expect(web.get_by_label("Title")).to_have_value("/")
            expect(box).to_be_hidden()
            web.get_by_label("Title").fill("")

    work_through(monkeypatch, visit)

"""Add repositories from the Projects page, and give the WADE check its own project."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from playwright.sync_api import Request, Route, expect

from tests.browser.test_briefing import show
from tests.browser.test_projects import slow
from tests.integration import test_new_repositories
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git
from tests.integration.test_jobs import _CHILD as CHILD
from wade.services import heads_up, jobs, new_repositories, personal, repo_groups
from wade.services.cockpit_server import CockpitServer

code = test_new_repositories.code
project = test_new_repositories.project


@pytest.fixture(autouse=True)
def real(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))

    def command(job: Any) -> list[str]:
        return [sys.executable, str(CHILD), str(job.common), job.id, "real", ""]

    monkeypatch.setattr(jobs, "_command", command)


def test_add_repositories_to_the_project_on_screen(code: Path, tab: Any) -> None:
    cli("project", "create", "Payments", "api")
    # A folder without a repository is refused once.
    with (
        CockpitServer(None, offline=True, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        ui.attended = ui.hosts = True
        view, dialog = web.locator("#view"), web.locator("#job")
        expect(web.locator("#fresh")).to_contain_text("Offline")
        show(web, "Payments")
        web.evaluate("location.hash = '/projects'")
        view.get_by_role("button", name="Add repositories").click()
        panel = view.get_by_role("region", name="Add repositories")
        expect(panel).to_contain_text("From " + str(code))
        rows = panel.locator(".finds")
        for hidden in ("api", "api-fix", "web-fix", "plain"):
            expect(rows.get_by_text(str(code / hidden), exact=True)).to_have_count(0)
        send = panel.locator(".actions .primary")
        expect(send).to_be_disabled()
        box = rows.get_by_role("checkbox", name="notes-app")
        box.check()
        # Reading the actions, which happens all the time, leaves the keyboard where it is.
        web.evaluate("import('/add.js').then(page => page.addJobsChanged())")
        expect(box).to_be_focused()
        path = panel.get_by_label("Folder of a repository")
        path.fill(str(code / "plain"))
        path.press("Enter")
        expect(panel).to_contain_text("There is no Git repository in this folder.")
        path.fill(str(code / "nested/deep"))
        path.press("Enter")
        expect(rows.get_by_role("checkbox", name="deep")).to_be_checked()
        expect(panel.get_by_label("Put them in")).to_have_value(repo_groups.find("Payments").id)
        # A newer reading leaves every choice in place.
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#fresh")).to_contain_text("Offline")
        expect(send).to_have_text("Add 2 repositories")
        send.click()
        expect(dialog.locator(".question")).to_contain_text("Add 2 repositories to WADE?")
        expect(dialog.locator(".question")).not_to_contain_text("null")
        expect(dialog.locator("dl")).to_contain_text("Payments")
        expect(dialog.locator("dl")).to_contain_text(str(code / "notes app"))
        dialog.get_by_role("button", name="No", exact=True).click()
        expect(panel).to_contain_text("Cancelled. Nothing was registered.")
        assert len(personal.registry().projects) == 1
        send.click()
        dialog.get_by_role("button", name="Add", exact=True).click()
        expect(panel).to_have_count(0)
        card = view.get_by_role("region", name="Payments")
        expect(card.locator(".tree li")).to_have_count(3)
        expect(card).to_contain_text("notes-app")
    assert {p.alias for p in personal.registry().projects} == {"api", "notes-app", "deep"}


def test_the_first_repository_comes_from_its_path(
    project: Path, tmp_path: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        ui.attended = ui.hosts = True
        web.locator("[data-page=settings]").click()
        web.get_by_role("button", name="Add repositories").click()
        view = web.locator("#view")
        view.get_by_role("button", name="Add repositories").click()
        panel = view.get_by_role("region", name="Add repositories")
        expect(panel).to_contain_text("Nothing to look beside yet. Add one by its path.")
        panel.get_by_label("Folder of a repository").fill(str(project))
        panel.get_by_role("button", name="Find").click()
        expect(panel.locator(".finds .option")).to_have_count(1)
        panel.get_by_role("button", name="Add 1 repository").click()
        web.locator("#job").get_by_role("button", name="Add", exact=True).click()
        expect(view.get_by_role("button", name="New project")).to_be_visible()
    assert [p.root for p in personal.registry().projects] == [project.resolve()]


def test_two_folders_with_one_name_get_two(code: Path, tab: Any) -> None:
    for place in ("more/web", "again/web"):
        git("clone", "-q", str(code / "api"), str(code / place))
    cli("repo", "add", str(code / "again/web"), "--as", "web-2")
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Offline")
        web.evaluate("location.hash = '/projects'")
        view.get_by_role("button", name="Add repositories").click()
        panel = view.get_by_role("region", name="Add repositories")
        rows = panel.locator(".finds")
        expect(rows.get_by_role("checkbox", name=re.compile(r"\/web$"))).to_have_count(1)
        panel.get_by_label("Folder of a repository").fill(str(code / "more/web"))
        slow(web, "projects")
        panel.get_by_label("Folder of a repository").press("Enter")
        # The page can be drawn again until the answer comes.
        web.evaluate("location.hash = '/'")
        web.evaluate("location.hash = '/projects'")
        expect(panel).to_contain_text("Looking…")
        # That answer changes the choice, so nothing starts before it.
        expect(panel.locator(".actions .primary")).to_be_disabled()
        # A case-sensitive filesystem can reserve another alias for the separate Web folder.
        other = not (code / "Web").samefile(code / "web")
        expect(rows.get_by_role("checkbox", name="web-4" if other else "web-3")).to_be_checked()
        expect(panel.get_by_label("Folder of a repository")).to_have_value("")
        expect(panel).not_to_contain_text("Looking…")
        expect(panel.locator(".actions .primary")).to_be_enabled()


def test_a_deleted_project_and_a_slow_search_say_so(
    code: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api")
    monkeypatch.setattr(new_repositories, "_SECONDS", -1.0)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Offline")
        web.evaluate("location.hash = '/projects'")
        show(web, "Payments")
        view.get_by_role("button", name="Add repositories").click()
        panel = view.get_by_role("region", name="Add repositories")
        expect(panel).to_contain_text("WADE did not see every folder")
        monkeypatch.setattr(new_repositories, "_SECONDS", 8.0)
        panel.get_by_label("Folder of a repository").fill(str(code / "web"))
        panel.get_by_label("Folder of a repository").press("Enter")
        send = panel.locator(".actions .primary")
        expect(send).to_be_enabled()
        cli("project", "delete", "Payments")
        web.get_by_role("button", name="Refresh").click()
        place = panel.get_by_label("Put them in")
        expect(place.locator("option:checked")).to_have_text("A deleted project")
        expect(send).to_be_disabled()
        place.select_option("")
        expect(send).to_be_enabled()


def test_the_check_keeps_its_own_project_and_the_view_is_read_first(code: Path, tab: Any) -> None:
    cli("repo", "add", str(code / "web"), "--as", "web")
    cli("project", "create", "Payments", "api")
    key = repo_groups.find("Payments").id
    asked: list[Any] = []

    def seen(request: Request) -> None:
        if request.url.endswith("/api/today"):
            asked.append(json.loads(request.post_data or "{}").get("first"))

    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.on("request", seen)
        expect(web.locator("#fresh")).to_contain_text("Offline")
        show(web, "web")
        web.evaluate("location.hash = '/check'")
        place = web.get_by_label("Repositories for the check")
        expect(place).to_have_value("")
        place.select_option(key)
        expect(web.locator("#view")).to_contain_text("Saved.")
        assert heads_up._load().choice.project == key
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#fresh")).to_contain_text("Offline")
        assert asked[-1] == ["web"]
        cli("project", "delete", "Payments")
        web.get_by_role("button", name="Refresh").click()
        expect(place).to_be_enabled()
        expect(place).to_have_value(key)
        expect(place.locator("option:checked")).to_have_text("A project that no longer exists")
        place.select_option("")
        expect(web.locator("#view")).to_contain_text("Saved.")
        assert heads_up._load().choice.project is None


def test_a_failed_scope_save_cannot_enable_a_broader_schedule(code: Path, tab: Any) -> None:
    cli("project", "create", "Payments", "api")
    project = repo_groups.find("Payments").id
    pending: list[Route] = []

    def intercept(route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        if body.get("change", {}).get("project") == project:
            pending.append(route)
        else:
            route.continue_()

    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=2) as web,
    ):
        web.route("**/api/check", intercept)
        web.evaluate("location.hash = '/check'")
        web.get_by_label("Repositories for the check").select_option(project)
        web.locator(".pill", has_text="1 hour").click()
        assert len(pending) == 1
        pending[0].fulfill(
            status=400,
            json={"message": "The project choice could not be saved."},
        )
        expect(web.get_by_role("status").filter(has_text="settings changed")).to_be_visible()
        assert heads_up._load().choice.every is None

"""What a developer notices between two looks at the page."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page as Tab
from playwright.sync_api import Route, expect

from tests.integration import test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git, github, pull
from tests.integration.test_jobs import reload, until
from wade.models.job import Job
from wade.services import page_settings
from wade.services.cockpit_server import CockpitServer
from wade.utils import desktop

project = test_daily.project


def hold_full_reading(web: Tab) -> list[Route]:
    held: list[Route] = []

    def route(request: Route) -> None:
        saved = json.loads(request.request.post_data or "{}").get("saved")
        request.continue_() if saved else held.append(request)

    web.route("**/api/today", route)
    return held


def test_the_page_opens_with_known_work_and_keeps_what_someone_types(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    github(monkeypatch, [pull(7, title="Known before", headRefName="other")])
    with (
        CockpitServer("client", offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        fresh = web.locator("#fresh")
        expect(fresh).to_contain_text("Updated")
        held = hold_full_reading(web)
        github(monkeypatch, [pull(8, title="Opened meanwhile", headRefName="another")])
        web.reload()
        expect(web.locator(".work", has_text="Known before")).to_be_visible()
        expect(fresh).to_have_text("Updating…")
        expect(web.locator(".health")).to_contain_text("Checking")
        until(lambda: held or web.wait_for_timeout(50))
        web.wait_for_timeout(300)
        assert len(held) == 1  # Drawing the saved work does not ask for a second reading.

        # The full reading arrives while someone writes. It leaves the page to them.
        web.evaluate("location.hash = '#/new-task'")
        title = web.get_by_label("Title")
        title.fill("Half a th")
        title.evaluate("node => { node.dataset.kept = ''; }")
        held.pop().continue_()
        expect(fresh).to_contain_text("Updated")
        web.keyboard.type("ought")
        expect(web.locator("[data-kept]")).to_have_value("Half a thought")
        title.fill("")
        web.get_by_role("button", name="Today", exact=True).click()
        expect(web.locator(".work", has_text="Opened meanwhile")).to_be_visible()


def test_an_opened_section_and_the_palette_stay(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "client")
    (project / "notes.txt").write_text("Loose edits")
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.locator(".work", has_text="Uncommitted changes").click()
        section = web.locator("details", has_text="changed path")
        section.locator("> summary").click()
        expect(web.get_by_text("notes.txt")).to_be_visible()
        section.evaluate("node => { node.dataset.old = ''; }")
        (project / "more.txt").write_text("Another one")
        web.get_by_role("button", name="Refresh", exact=True).click()
        expect(web.locator("[data-old]")).to_have_count(0)
        expect(web.get_by_text("more.txt")).to_be_visible()  # The count in its name changed.
        section.locator("> summary").click()
        web.get_by_role("button", name="Refresh", exact=True).click()
        expect(web.locator("#fresh")).to_contain_text("Offline")
        expect(web.get_by_text("more.txt")).to_be_hidden()

        with web.expect_response("**/api/page"):
            web.get_by_label("Color theme").select_option("dark")
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("html")).to_have_attribute("data-theme", "dark")
        expect(web.get_by_label("Color theme")).to_have_value("dark")


def test_the_standup_starts_with_the_last_working_day(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    git("switch", "-qc", "elsewhere")
    cli("repo", "add", "--as", "client")
    then = datetime.now(UTC) - timedelta(days=1)
    while then.astimezone().weekday() > 4:
        then -= timedelta(days=1)
    done = pull(6, title="Shipped before", headRefName="done", state="MERGED")
    done["createdAt"] = done["mergedAt"] = then.isoformat()
    done["headRefOid"], done["changes"] = "c" * 40, {"nodes": []}
    github(monkeypatch, [done])
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        web.context.grant_permissions(["clipboard-read", "clipboard-write"])
        view = web.locator("#view")
        # The panel shows today's commit and counts the rest.
        view.get_by_role("button", name="View standup").click()
        day = f"{then.astimezone():%A}"
        expect(view.get_by_role("heading", name=day)).to_be_visible()
        view.get_by_role("button", name="Copy update").click()
        expect(view.get_by_role("button", name="Copied")).to_be_visible()
        copied = web.evaluate("navigator.clipboard.readText()")
        assert copied.startswith(day) and "• Shipped before" in copied
        assert copied.index("\n\nToday\n• client") > copied.index("Shipped before")


def test_leaving_an_action_offers_a_notification(
    page: Any, start: Callable[..., Job], tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop, "supported", lambda: True)
    job = start("ask")
    until(lambda: reload(job).question)
    with tab(page.server) as web:
        web.locator("#running button").first.click()
        choice = web.get_by_label("Notify me on this computer")
        expect(choice).to_be_checked()
        with web.expect_response("**/api/page"):
            choice.uncheck()
        assert not page_settings.load().notify
        web.reload()  # The panel is still open.
        expect(choice).not_to_be_checked()
        # The page says whether someone looks at it, and at once when they leave.
        with web.expect_request(
            lambda r: r.url.endswith("/api/jobs") and not r.post_data_json["watching"]
        ) as asked:
            web.evaluate("document.hasFocus = () => false; dispatchEvent(new Event('blur'))")
        assert asked.value.post_data_json["viewer"]

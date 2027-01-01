"""Turning on the WADE check, asking for one now, and what it says in Today."""

from __future__ import annotations

import re
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from playwright.sync_api import Route, expect

from tests.browser.test_briefing import show
from tests.integration import test_heads_up
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git
from tests.integration.test_heads_up import FIX, SAID, answer, failing, server
from wade.models.continuity import TaskKey
from wade.models.daily import Coverage, ProjectFacts, TaskFact
from wade.models.reading import FailedChecks
from wade.services import cockpit, daily, heads_up, personal, repo_groups

project = test_heads_up.project
asked = test_heads_up.asked


def test_a_developer_chooses_what_and_how_often(
    tab: Any, asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The PR's page asks GitHub about it.
    none = FailedChecks(head="b", checks=())
    monkeypatch.setattr(cockpit, "failed_checks", lambda *_: none)
    cli("project", "create", "Later")
    with server() as ui, browser(ui), tab(ui) as web:
        tips = web.get_by_role("region", name="Tips")
        tips.get_by_role("button", name="Set up").click()
        expect(web.get_by_role("heading", name="WADE check", exact=True)).to_be_visible()
        saved = web.get_by_role("status").filter(has_text="Saved.")
        for name in ("Merging", "AI tools at work", "Next tasks", "Reviews and approvals"):
            web.locator(".tile", has_text=name).click()
            expect(web.get_by_role("checkbox", name=name)).not_to_be_checked()
        last = web.get_by_role("checkbox", name="CI failures")
        expect(last).to_be_disabled()  # It needs something to look at.
        web.locator(".pill", has_text="1 hour").click()
        expect(web.get_by_role("radio", name="1 hour")).to_be_checked()
        expect(saved).to_contain_text("WADE checks every hour")
        logs = web.get_by_role("checkbox", name="Find out why CI failed")
        expect(logs).not_to_be_checked()
        disclosure = web.get_by_text("Titles, dates and states from all registered repositories.")
        expect(disclosure).to_be_visible()
        web.locator(".tile", has_text="Find out why CI failed").click()
        expect(web.get_by_text("plus excerpts from failed checks")).to_be_visible()
        expect(saved).to_be_visible()
        wish = web.get_by_role("textbox", name="Anything else?")
        wish.fill("Tell me about old PRs")
        wish.blur()
        expect(saved).to_be_visible()
        web.reload()
        expect(wish).to_have_value("Tell me about old PRs")
        expect(last).to_be_checked()
        expect(logs).to_be_checked()
        choice = heads_up._load().choice
        assert choice.logs
        assert (choice.every, choice.topics, choice.wish) == (60, ("ci",), "Tell me about old PRs")
        assert asked.call_count == 0

        ready = threading.Event()
        asked.side_effect = lambda *_, **__: ready.wait(20) and answer(SAID)
        web.get_by_role("button", name="Check now").click()
        expect(web.get_by_text("Checking. This can take a minute.")).to_be_visible()
        # Leaving the page neither stops a check nor starts a second one.
        web.locator("#back").click()
        # Today can have been read just before the check began.
        expect(tips).to_contain_text(re.compile("Checking your work|Checks every hour"))
        tips.get_by_role("button", name="Change").click()
        expect(web.get_by_text("Checking. This can take a minute.")).to_be_visible()
        ready.set()
        expect(web.get_by_text("One thing deserves your attention.")).to_be_visible()
        expect(web.locator(".latest")).to_contain_text(SAID["title"])
        web.get_by_role("button", name="Check now").click()
        expect(web.get_by_text("Nothing new. WADE found this earlier:")).to_be_visible()
        # The result follows the header, including membership changes from another terminal.
        cli("project", "add", "Later", "client")
        web.locator("#refresh").click()
        show(web, "Later")
        expect(web.locator(".latest")).to_contain_text(SAID["title"])
        cli("project", "remove", "Later", "client")
        web.locator("#refresh").click()
        expect(web.get_by_text("WADE found something outside Later.")).to_be_visible()
        expect(web.locator(".latest")).to_have_count(0)
        web.locator("#view").get_by_role("button", name="Show all repositories").click()
        expect(web.locator(".latest")).to_contain_text(SAID["title"])
        assert asked.call_count == 1

        web.locator("#back").click()
        found = tips.locator(".heads-up")
        expect(found).to_contain_text("CI failed on PR #20")
        expect(found).to_contain_text("Suggested by Claude Code")
        expect(found.locator(".by > [data-tool=claude]")).to_have_count(1)
        found.get_by_role("button", name="Open PR #20").click()
        expect(web.get_by_role("heading", name="Keep one retry", level=1)).to_be_visible()
        web.go_back()
        found.get_by_role("button", name="Dismiss").click()
        expect(found).to_have_count(0)
        web.reload()
        expect(tips).to_contain_text("Checks every hour")
        expect(found).to_have_count(0)


def test_a_fix_for_a_pr_from_elsewhere_can_be_copied(
    tab: Any, asked: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing(monkeypatch)
    asked.return_value = answer({**SAID, "fix": FIX})
    heads_up._choose(heads_up.CheckChange(topics=("ci",), logs=True))
    with server() as ui, browser(ui), tab(ui) as web:
        ui.check.run(asked=True)
        web.reload()
        found = web.get_by_role("region", name="Tips").locator(".heads-up")
        expect(found).to_contain_text("Likely cause: " + FIX["cause"])
        found.get_by_role("button", name="See the prepared fix").click()
        cause = web.locator(".cause")
        expect(cause).to_contain_text("Reset the count.")
        expect(cause.get_by_role("button", name="Copy fix")).to_be_visible()
        expect(cause.get_by_role("textbox")).to_have_count(0)


def test_a_refresh_during_a_click_does_not_lose_it(tab: Any, asked: Mock) -> None:
    asked.return_value = answer(None)
    with server() as ui, browser(ui), tab(ui) as web:
        tips = web.get_by_role("region", name="Tips")
        tips.get_by_role("button", name="Set up", exact=True).click()
        web.get_by_role("button", name="Check now").hover()
        web.mouse.down()
        with web.expect_response("**/api/today"):
            web.evaluate("document.querySelector('#refresh').click()")
        expect(web.locator("#refresh")).to_be_enabled()
        web.mouse.up()
        expect(web.get_by_text("Nothing needs you.")).to_be_visible()


def test_check_now_keeps_the_membership_confirmed_by_the_panel(tab: Any, asked: Mock) -> None:
    root = personal.by_alias("client").root
    twin = root.parent / "twin"
    git("clone", "-q", str(root), str(twin))
    cli("repo", "add", str(twin), "--as", "twin")
    cli("project", "create", "Client", "client")
    selected = repo_groups.find("Client").id
    with server() as ui, browser(ui), tab(ui, refusals=1) as web:
        tips = web.get_by_role("region", name="Tips")
        tips.get_by_role("button", name="Set up", exact=True).click()
        web.get_by_role("combobox", name="Repositories for the check").select_option(selected)
        expect(web.get_by_text("Saved. The check is off.")).to_be_visible()

        cli("project", "add", "Client", "twin")
        with web.expect_response("**/api/today") as reading:
            web.locator("#refresh").click()
        groups = reading.value.json()["projects"]["projects"]
        assert {row["id"]: row["repositories"] for row in groups}[selected] == ["client", "twin"]
        expect(web.locator("#refresh")).to_be_enabled()

        web.get_by_role("button", name="Check now").click()
        expect(web.get_by_text("The repositories of this check changed.")).to_be_visible()
        asked.assert_not_called()


@pytest.mark.parametrize("closed", [False, True])
def test_today_keeps_shared_task_recommendations_with_the_selected_readers(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch, closed: bool
) -> None:
    cli("repo", "add", str(project), "--as", "client")
    root = personal.by_alias("client").root
    twin = root.parent / "twin"
    git("clone", "-q", str(root), str(twin))
    cli("repo", "add", str(twin), "--as", "twin")
    cli("project", "create", "Client", "client")
    cli("project", "create", "Both", "client", "twin")
    now = datetime.now(UTC)
    key = TaskKey(provider="clickup", scope="workspace", task_id="86Ab")
    earlier = TaskFact(
        key=key,
        title="Fix payment",
        status="Ready",
        closed=False,
        assigned=True,
        observed_at=now - timedelta(minutes=1),
    )
    latest = earlier.model_copy(
        update={
            "closed": closed,
            "blocked": not closed,
            "status": "Done" if closed else "Blocked",
            "observed_at": now,
        }
    )

    def provider(facts: ProjectFacts, *_: object, **__: object) -> ProjectFacts:
        alias = facts.project.alias
        task = earlier if alias == "client" else latest
        facts.tasks[key] = task
        facts.sources.append(Coverage(project=alias, source="clickup", state="current", at=now))
        return facts

    monkeypatch.setattr(daily, "_providers", provider)
    with server() as ui, browser(ui), tab(ui) as web:
        start = web.get_by_role("button", name="Start", exact=True)
        expect(start).to_have_count(0)
        show(web, "Both")
        expect(start).to_have_count(0)
        show(web, "Client")
        expect(web.locator(".hero")).to_contain_text("Fix payment")
        expect(start).to_be_visible()
        show(web, "Both")
        expect(start).to_have_count(0)


def test_the_last_of_two_quick_changes_stays(tab: Any, asked: Mock) -> None:
    with server() as ui, browser(ui), tab(ui) as web:
        tips = web.get_by_role("region", name="Tips")
        tips.get_by_role("button", name="Set up", exact=True).click()
        held: list[Route] = []

        def slow(route: Route) -> None:
            if not held and '"every":60' in (route.request.post_data or ""):
                held.append(route)
            else:
                route.continue_()

        web.route("**/api/check", slow)
        web.locator(".pill", has_text="1 hour").click()
        web.locator(".pill", has_text="Off").click()
        web.wait_for_timeout(500)
        assert heads_up._load().choice.every is None and len(held) == 1
        held[0].continue_()
        expect(web.get_by_text("Saved. The check is off.")).to_be_visible()
        assert heads_up._load().choice.every is None
        expect(web.get_by_role("radio", name="Off")).to_be_checked()


def test_a_scheduled_heads_up_appears_by_itself(tab: Any, asked: Mock) -> None:
    with server() as ui, browser(ui), tab(ui) as web:
        tips = web.get_by_role("region", name="Tips")
        expect(tips.get_by_role("button", name="Set up")).to_be_visible()
        heads_up._choose(heads_up.CheckChange(every=15))
        ui.check._next = 0.0
        expect(tips.locator(".heads-up")).to_contain_text(SAID["title"])
        expect(tips).to_contain_text("Checks every 15 minutes")
        assert asked.call_count == 1

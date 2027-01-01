"""What Today points out by itself, and what it says to someone who comes back."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.integration import test_daily
from tests.integration.test_briefing import ago, changed
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git, github, pull
from wade.models.brief import Visit, Visits
from wade.services import job_views, visits
from wade.services.cockpit_server import CockpitServer

project = test_daily.project


def show(web: Page, name: str) -> None:
    """Choose what every page shows, in the header."""
    web.get_by_role("button", name="Change what WADE shows").click()
    # A repository also names its projects, so match what the option is called.
    web.locator("#scope-list .option-row").filter(
        has=web.locator(".option-name").get_by_text(name, exact=True)
    ).click()


def left(**time: float) -> None:
    looked = Visit(looked=datetime.now(UTC) - timedelta(**time))
    visits._save(lambda _: Visits(pages={"": looked}))


@pytest.fixture
def two_projects(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    other = project.parent / "second"
    git("clone", "-q", str(project), str(other))
    git("-C", str(other), "remote", "set-url", "origin", "https://github.com/acme/second")
    cli("repo", "add", "--as", "client")
    cli("repo", "add", str(other), "--as", "second")
    # Each repository has a different last working day.
    when = datetime.now(UTC)
    pages = {}
    for number, name in enumerate(("client", "second"), start=17):
        when -= timedelta(days=1)
        while when.astimezone().weekday() > 4:
            when -= timedelta(days=1)
        rows = []
        for n, title, at in (
            (number, f"{name} release", datetime.now(UTC)),
            (number - 10, f"{name} earlier", when),
        ):
            rows.append(
                pull(
                    n,
                    title=title,
                    headRefName=f"topic-{n}",
                    headRepository={"nameWithOwner": f"acme/{name}"},
                    url=f"https://github.com/acme/{name}/pull/{n}",
                    state="MERGED",
                    createdAt=at.isoformat(),
                    mergedAt=at.isoformat(),
                    changes={"nodes": []},
                )
            )
        repo = {
            "nameWithOwner": f"acme/{name}",
            "defaultBranchRef": {"name": "main"},
            **test_daily.listed(rows),
            "issues": {"nodes": []},
        }
        pages[name] = json.dumps({"data": {"viewer": {"login": "dev"}, "repository": repo}})

    def answer(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        name = next(arg[5:] for arg in cmd if arg.startswith("name="))
        return subprocess.CompletedProcess(cmd, 0, pages[name])

    monkeypatch.setattr("wade.providers.daily.run", answer)
    left(hours=2)


def test_return_acknowledges_only_the_selected_repository(two_projects: None, tab: Any) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Updated")
        summary = web.get_by_role("region", name="Since you left")
        events = summary.locator(".event")
        expect(events).to_have_count(2)
        show(web, "client")
        expect(events).to_have_count(1)
        expect(summary).to_contain_text("client release")
        with web.expect_response("**/api/brief"):
            summary.get_by_role("button", name="Got it").click()
        expect(summary).to_be_hidden()
        show(web, "second")
        expect(summary).to_contain_text("second release")
        web.reload()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(events).to_have_count(1)
        expect(summary).to_contain_text("second release")
        summary.get_by_role("button", name="Got it").click()
        expect(summary).to_be_hidden()


def test_standup_display_and_copy_follow_the_repository(two_projects: None, tab: Any) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Updated")
        web.evaluate("""() => Object.defineProperty(navigator, "clipboard", {
            value: {writeText: async text => window.copied = text}
        })""")
        view = web.locator("#view")
        expect(view.locator(".digest")).to_contain_text("client release")
        held: list[Route] = []
        web.route("**/api/standup", held.append, times=1)
        show(web, "second")
        expect(view).to_contain_text("Reading standup")
        expect(view.get_by_role("button", name="Copy", exact=True)).to_have_count(0)
        held.pop().continue_()
        expect(view.locator(".digest")).to_contain_text("second release")
        expect(view.locator(".digest")).not_to_contain_text("client release")
        view.get_by_role("button", name="Copy", exact=True).click()
        copied = web.evaluate("window.copied")
        assert "second earlier" in copied and "second release" in copied and "client" not in copied
        view.get_by_role("button", name="View standup").click()
        expect(view).to_contain_text("second earlier")
        expect(view).not_to_contain_text("client")
        show(web, "client")
        expect(view).to_contain_text("client earlier")
        expect(view).not_to_contain_text("second release")
        view.get_by_role("button", name="Copy update").click()
        copied = web.evaluate("window.copied")
        assert "client earlier" in copied and "client release" in copied and "second" not in copied
        show(web, "All repositories")
        expect(view).to_contain_text("second release")
        expect(view).to_contain_text("client release")


def test_standup_keeps_failed_ci_and_requested_changes_in_the_copy(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    pr = pull(title="Retry once", reviewDecision="CHANGES_REQUESTED")
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "FAILURE"
    github(monkeypatch, [pr])
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        web.evaluate("""() => Object.defineProperty(navigator, "clipboard", {
            value: {writeText: async text => window.copied = text}
        })""")
        view = web.locator("#view")
        status = "ready for review · CI failed · changes requested"
        expect(view.locator(".digest")).to_contain_text(status)
        view.get_by_role("button", name="Copy", exact=True).click()
        assert status in web.evaluate("window.copied")
        view.get_by_role("button", name="View standup").click()
        expect(view).to_contain_text(status)
        web.evaluate("window.copied = null")
        view.get_by_role("button", name="Copy update").click()
        assert status in web.evaluate("window.copied")


def test_someone_who_comes_back_sees_what_happened(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    ended = [
        pull(
            number,
            title=f"Finished change {number}",
            headRefName=f"done-{number}",
            state="MERGED",
            mergedAt=ago(hours=number),
        )
        for number in range(1, 8)
    ]
    files = changed("src/retry.py")
    mine = pull(20, title="Keep one retry", headRefName="mine", files=files)
    theirs = pull(21, title="Rename the store", headRefName="theirs", files=files)
    theirs |= {"viewerDidAuthor": False, "author": {"login": "ana"}, "createdAt": ago(days=3)}
    mine["createdAt"] = theirs["createdAt"]
    github(monkeypatch, [mine, theirs, *ended])
    left(hours=20)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        summary = web.get_by_role("region", name="Since you left")
        rows = summary.locator(".event")
        expect(rows).to_have_count(5)
        expect(rows.first).to_contain_text("Finished change 1")
        expect(rows.first).to_contain_text("PR #1 merged into feature/payments")
        summary.get_by_role("button", name="Show 2 more").click()
        expect(rows).to_have_count(7)
        expect(rows.nth(5)).to_be_focused()

        # A row and a tip lead to the work, where the actions are.
        rows.first.click()
        expect(web.locator("#title")).to_have_text("Finished change 1")
        web.go_back()
        tips = web.get_by_role("region", name="Tips")
        expect(tips).to_contain_text("PR #20 and PR #21 overlap")
        tips.get_by_role("button", name="Open PR #20").click()
        expect(web.locator("#title")).to_have_text("Keep one retry")
        web.go_back()

        # It stays after a reload, until someone is done with it.
        web.reload()
        expect(rows).to_have_count(5)
        summary.get_by_role("button", name="Got it").click()
        expect(summary).to_be_hidden()
        tips.get_by_role("button", name=re.compile("^Dismiss · PR #20")).click()
        expect(tips.locator(".tip")).to_have_count(0)
        with web.expect_response("**/api/today"):
            web.reload()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(web.locator(".queue")).to_contain_text("Keep one retry")
        expect(summary).to_be_hidden()
        expect(tips.locator(".tip")).to_have_count(0)


def test_a_refresh_never_brings_back_what_someone_closed_meanwhile(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    done = pull(1, title="Finished", headRefName="done", state="MERGED", mergedAt=ago(hours=1))
    files = changed("src/retry.py")
    mine = pull(20, title="Keep one retry", headRefName="mine", files=files)
    theirs = pull(21, title="Rename the store", headRefName="theirs", files=files)
    github(monkeypatch, [mine, theirs, done])
    left(hours=20)
    late: list[Any] = []
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        summary = web.get_by_role("region", name="Since you left")
        tip = web.get_by_role("region", name="Tips").locator(".tip")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        for close in (
            summary.get_by_role("button", name="Got it"),
            web.get_by_role("button", name=re.compile("^Dismiss · PR #20")),
        ):
            # WADE has answered, but the page has not heard it yet.
            web.route("**/api/today", lambda r: late.append((r, r.fetch())), times=1)
            web.locator("#refresh").click()
            while not late:
                web.wait_for_timeout(20)
            close.click()
            route, answer = late.pop()
            route.fulfill(response=answer)
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(summary).to_be_hidden()
        expect(tip).to_have_count(0)


def test_a_tool_that_went_quiet_becomes_a_tip(
    start: Any, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui):
        start("stubborn")
        with tab(ui) as web:
            tips = web.get_by_role("region", name="Tips")
            expect(web.locator("#running")).to_contain_text("Example")
            expect(tips).to_contain_text("Want a heads-up")
            expect(tips.locator(".tip")).to_have_count(0)
            monkeypatch.setattr(job_views, "_QUIET", timedelta())
            # The page follows its actions, so this needs no new reading.
            expect(tips).to_contain_text("“Example” may be waiting for you")
            expect(tips).to_contain_text("No output since")
            tips.get_by_role("button", name="Take a look").click()
            expect(web.locator("#job")).to_be_visible()

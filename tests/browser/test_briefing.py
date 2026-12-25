"""What Today points out by itself, and what it says to someone who comes back."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.integration import test_daily
from tests.integration.test_briefing import ago, changed
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git, github, pull
from wade.models.brief import Visit, Visits
from wade.services import job_views, visits
from wade.services.cockpit_server import CockpitServer

project = test_daily.project


def left(**time: float) -> None:
    looked = Visit(looked=datetime.now(UTC) - timedelta(**time))
    visits._save(lambda _: Visits(pages={"": looked}))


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
        expect(tips).to_be_hidden()
        with web.expect_response("**/api/today"):
            web.reload()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(web.locator(".queue")).to_contain_text("Keep one retry")
        expect(summary).to_be_hidden()
        expect(tips).to_be_hidden()


def test_a_tool_that_went_quiet_becomes_a_tip(
    start: Any, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui):
        start("stubborn")
        with tab(ui) as web:
            tips = web.get_by_role("region", name="Tips")
            expect(web.locator("#running")).to_contain_text("Example")
            expect(tips).to_be_hidden()
            monkeypatch.setattr(job_views, "_QUIET", timedelta())
            # The page follows its actions, so this needs no new reading.
            expect(tips).to_contain_text("“Example” may be waiting for you")
            expect(tips).to_contain_text("No output since")
            tips.get_by_role("button", name="Take a look").click()
            expect(web.locator("#job")).to_be_visible()

"""Turning on the WADE check, asking for one now, and what it says in Today."""

from __future__ import annotations

import threading
from typing import Any
from unittest.mock import Mock

from playwright.sync_api import expect

from tests.integration import test_heads_up
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_heads_up import SAID, answer, server
from wade.services import heads_up

project = test_heads_up.project
asked = test_heads_up.asked


def test_a_developer_chooses_what_and_how_often(tab: Any, asked: Mock) -> None:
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
        wish = web.get_by_role("textbox", name="Anything else?")
        wish.fill("Tell me about old PRs")
        wish.blur()
        expect(saved).to_be_visible()
        web.reload()
        expect(wish).to_have_value("Tell me about old PRs")
        expect(last).to_be_checked()
        choice = heads_up._load().choice
        assert (choice.every, choice.topics, choice.wish) == (60, ("ci",), "Tell me about old PRs")
        assert asked.call_count == 0

        ready = threading.Event()
        asked.side_effect = lambda *_, **__: ready.wait(20) and answer(SAID)
        web.get_by_role("button", name="Check now").click()
        expect(web.get_by_text("Checking. This can take a minute.")).to_be_visible()
        # Leaving the page neither stops a check nor starts a second one.
        web.locator("#back").click()
        expect(tips).to_contain_text("Checks every hour")
        tips.get_by_role("button", name="Change").click()
        expect(web.get_by_text("Checking. This can take a minute.")).to_be_visible()
        ready.set()
        expect(web.get_by_text("One thing deserves your attention.")).to_be_visible()
        expect(web.locator(".found")).to_contain_text(SAID["title"])
        assert asked.call_count == 1

        web.locator("#back").click()
        found = tips.locator(".heads-up")
        expect(found).to_contain_text("CI failed on PR #20")
        expect(found).to_contain_text("Suggested by Claude Code")
        found.get_by_role("button", name="Open PR #20").click()
        expect(web.get_by_role("heading", name="Keep one retry", level=1)).to_be_visible()
        web.go_back()
        found.get_by_role("button", name="Dismiss").click()
        expect(found).to_have_count(0)
        web.reload()
        expect(tips).to_contain_text("Checks every hour")
        expect(found).to_have_count(0)


def test_a_scheduled_heads_up_appears_by_itself(tab: Any, asked: Mock) -> None:
    with server() as ui, browser(ui), tab(ui) as web:
        tips = web.get_by_role("region", name="Tips")
        expect(tips.get_by_role("button", name="Set up")).to_be_visible()
        heads_up._choose(heads_up.CheckChoice(every=15))
        ui.check._next = 0.0
        expect(tips.locator(".heads-up")).to_contain_text(SAID["title"])
        expect(tips).to_contain_text("Checks every 15 minutes")
        assert asked.call_count == 1

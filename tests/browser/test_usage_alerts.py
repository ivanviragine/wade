"""Pick a level, get told on every page, and ask WADE what to use instead."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from crossby.ai_tools import AbstractAITool, account_usage
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus
from playwright.sync_api import expect

from tests.integration.test_jobs import Page as Api
from wade.utils import desktop


def account(name: str, *levels: float) -> AccountUsage:
    now = datetime.now(UTC)
    return AccountUsage(
        status=UsageStatus.AVAILABLE,
        source="test",
        observed_at=now,
        windows=tuple(
            QuotaWindow(
                name=name,
                window_id=str(minutes),
                used_percent=level,
                window_minutes=minutes,
                resets_at=now + timedelta(days=2),
            )
            for level, minutes in zip(levels, (10080, 300), strict=False)
        ),
    )


def test_a_level_brings_a_warning_that_leads_to_advice(
    page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = [
        (AIToolID.CLAUDE, account("Claude Pro", 16, 55)),
        (AIToolID.CODEX, account("codex", 96)),
        (AIToolID.GROK, account("Plus", 0)),
    ]
    notify = Mock(return_value=True)
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: found)
    monkeypatch.setattr(desktop, "notify", notify)
    monkeypatch.setattr(desktop, "supported", lambda: True)
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    page.server.attended = True
    with tab(page.server) as web:
        web.get_by_role("button", name="Usage", exact=True).click()
        level = web.get_by_label("Tell me when a limit reaches")
        expect(level).to_have_value("")
        marks = web.locator(".account-grid h3 > .ai-tool-icon")
        expect(marks).to_have_count(3)
        assert marks.evaluate_all("all => all.map(mark => mark.dataset.tool)") == [
            "claude",
            "codex",
            "grok",
        ]
        alerts = web.get_by_role("region", name="AI account limits")
        expect(alerts).to_be_hidden()
        level.select_option("80")
        expect(alerts).to_contain_text("Codex is at 96%")
        expect(alerts.locator(".badge > [data-tool=codex]")).to_have_count(1)
        expect(alerts).to_contain_text("Grok Build and Claude Code have more room.")
        expect(web.locator("progress.amber")).to_have_count(1)
        assert notify.call_args.args[0] == "WADE · Codex is at 96%"
        web.get_by_role("button", name="Tasks", exact=True).click()
        web.set_viewport_size({"width": 375, "height": 760})
        assert web.evaluate("document.documentElement.scrollWidth <= innerWidth")
        alerts.get_by_role("button", name="Ask WADE").click()
        chat = web.locator("#chat")
        entry = chat.get_by_label("Message WADE")
        question = "Codex is at 96%. Which AI tool should I use for my next tasks?"
        expect(entry).to_have_value(question)
        expect(chat.get_by_role("button", name="Start terminal")).to_be_enabled()
        expect(chat.locator("#chat-tool-icon")).to_have_attribute("aria-label", "Claude Code")
        entry.fill("")
        chat.get_by_role("button", name="Close chat").click()
        alerts.get_by_role("button", name="Dismiss").click()
        expect(alerts).to_be_hidden()
        # The same limit can fill up again next week, in a tab that stayed open.
        for level_now in (10, 97):
            found[1] = (AIToolID.CODEX, account("codex", level_now))
            page.server.limits._readings = None
            page.server.alerts.check()
        expect(alerts).to_contain_text("Codex is at 97%")
        alerts.get_by_role("button", name="Dismiss").click()
        expect(alerts).to_be_hidden()
        web.reload()
        expect(web.get_by_role("heading", name="Tasks", exact=True)).to_be_visible()
        web.wait_for_timeout(500)
        expect(alerts).to_be_hidden()
        web.get_by_role("button", name="Usage", exact=True).click()
        expect(level).to_have_value("80")
    assert notify.call_count == 2

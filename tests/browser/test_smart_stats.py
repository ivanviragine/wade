"""Exercise the Usage → Ask handoff without contacting an account or model."""

from typing import Any

import pytest
from crossby.ai_tools import AbstractAITool, account_usage
from crossby.models.ai import AIToolID
from playwright.sync_api import expect

from tests.integration.test_jobs import Page as Api


def test_ask_about_usage_preserves_the_question_and_waits_for_send(
    page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: [])
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    page.server.attended = True
    with tab(page.server) as web:
        web.set_viewport_size({"width": 375, "height": 760})
        web.get_by_role("button", name="Usage", exact=True).click()
        button = web.get_by_role("button", name="Ask WADE about costs", exact=True)
        expect(button).to_be_visible()
        assert web.evaluate("document.documentElement.scrollWidth <= innerWidth")
        button.click()
        chat = web.locator("#chat")
        entry = chat.get_by_label("Message WADE")
        expect(entry).to_have_value(
            "For client, which tasks cost the most, why, and "
            "what could we do differently next time?"
        )
        entry.fill("Show task costs for client")
        entry.press("Escape")
        button.click()
        expect(entry).to_have_value("Show task costs for client")
        page.server.hosts = page.server.launches = False
        chat.get_by_role("button", name="Start terminal").click()
        expect(chat).to_contain_text("Show task costs for client")

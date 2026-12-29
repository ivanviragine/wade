"""Exercise the Usage → Ask handoff without contacting an account or model."""

from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool, account_usage
from crossby.models.ai import AIToolID
from playwright.sync_api import expect

from tests.integration.test_ask_chat import reply
from tests.integration.test_jobs import Page as Api


def test_ask_about_usage_preserves_the_question_and_waits_for_send(
    page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask = Mock(return_value=reply(answer="No deliveries yet."))
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: [])
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    monkeypatch.setattr(api, "ask", ask)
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
        ask.assert_not_called()
        chat.get_by_role("button", name="Send").click()
        expect(chat).to_contain_text("No deliveries yet.")
        assert '"stats": {"client":' in ask.call_args.args[0].prompt

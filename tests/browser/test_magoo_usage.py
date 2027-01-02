"""Inspect a stored review without consulting Magoo or a model."""

from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.integration import test_delivery_status, test_magoo
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_delivery import Host, invoke
from wade.services.cockpit_server import CockpitServer

panel = test_magoo.panel


def test_magoo_usage(host: Host, panel: Path, tab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    test_magoo.settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "usage")
    assert "Ready for review" in invoke("implement", "42")
    test_delivery_status.register(monkeypatch)
    before = (panel / "calls").read_text()
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.locator(".queue .work").first.click()
        web.get_by_text("Reviews and usage", exact=True).click()
        web.locator("summary", has_text="Saved review").first.click()
        expect(web.get_by_text("magoo report 51 --open", exact=True)).to_be_visible()
        web.get_by_role("button", name="Usage", exact=True).click()
        expect(web.get_by_text("Smart stats", exact=True)).to_be_visible()
        expect(web.get_by_text("Direct coverage ·", exact=False).first).to_be_visible()
        expect(web.get_by_text("modeled from tokens or quota", exact=False)).to_be_visible()
        expect(
            web.locator(".usage-entry .tag:visible").filter(has_text="Provider").first
        ).to_be_visible()
        expect(web.get_by_text("Forecasts need three comparable", exact=False)).to_be_visible()
        web.get_by_text("By task", exact=True).click()
        web.locator("summary", has_text="42 · $0.1500 reported").click()
        review = web.locator("summary:visible", has_text="Magoo review 51 · revision 25")
        review.click()
        entry = review.locator("..")
        expect(entry).to_contain_text("$0.0000 · 1/1 priced · 0/1 timed")
        expect(entry).to_contain_text("4.0s (4/4 timed)")
        expect(entry).to_contain_text("2 claims · 0 confirmed · 2 dropped")
        expect(entry).to_contain_text("$0.1200 across 3 priced reviews")
        expect(entry).not_to_contain_text("Discussion")
    assert before == (panel / "calls").read_text()

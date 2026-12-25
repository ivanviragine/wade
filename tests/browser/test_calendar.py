"""Connect a calendar without leaving the page, except to approve it in the Google account."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from playwright.sync_api import Route, expect

from tests.browser.test_workflow import work_through
from tests.integration import test_daily
from tests.integration.test_calendar import CLIENT
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_cockpit_calendar import FILE, google, save
from tests.integration.test_daily import cli
from wade.services import approval
from wade.services.cockpit_server import CockpitServer

project = test_daily.project


def consent(route: Route) -> None:
    """Google's page, with a real link back to the address that WADE listens on."""
    query = parse_qs(urlsplit(route.request.url).query)
    back = f"{query['redirect_uri'][0]}?state={query['state'][0]}&code=private_code"
    route.fulfill(content_type="text/html", body=f'<a href="{back}">Allow</a>')


def test_connect_from_today_and_disconnect(
    project: Path, tab: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "client")
    monkeypatch.setattr(httpx, "post", google)
    monkeypatch.setattr(approval, "under_agent", lambda: False)
    good = tmp_path / "client.json"
    good.write_text(FILE)
    web = tmp_path / "web.json"
    web.write_text(json.dumps({"web": CLIENT}))

    def visit(ui: CockpitServer) -> None:
        ui.attended = True
        with tab(ui, refusals=1) as page:
            page.context.route("https://accounts.google.com/**", consent)
            page.get_by_role("button", name="Connect calendar").click()
            expect(page.get_by_role("heading", name="Calendar", exact=True)).to_be_visible()
            connect = page.get_by_role("button", name="Connect", exact=True)
            expect(connect).to_be_disabled()
            page.get_by_label("Choose file").set_input_files(web)
            connect.click()
            expect(page.get_by_text("This file belongs to a web app.")).to_be_visible()
            page.get_by_label("Choose file").set_input_files(good)
            connect.click()

            panel = page.locator("#job")
            expect(panel.get_by_text("No titles, guests or places.")).to_be_visible()
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel.get_by_text("Cancelled. No calendar connected.")).to_be_visible()
            panel.get_by_role("button", name="Back to work").click()

            # The page was drawn again. The chosen file is still there for another try.
            expect(page.get_by_text("client.json")).to_be_visible()
            connect.click()
            panel.get_by_role("button", name="Connect", exact=True).click()
            with page.context.expect_page() as opened:
                panel.get_by_role("link", name="Continue to Google").click()
            opened.value.get_by_role("link", name="Allow").click()
            expect(opened.value.get_by_text("Return to WADE to finish.")).to_be_visible()
            opened.value.close()
            expect(panel.get_by_text("Google Calendar connected.")).to_be_visible()
            panel.get_by_role("button", name="Back to work").click()
            expect(page.get_by_text("Connected", exact=True)).to_be_visible()

            page.get_by_role("link", name="Today").first.click()
            expect(page.get_by_role("button", name="Connect calendar")).to_have_count(0)
            page.get_by_role("button", name="Calendar settings").click()
            page.get_by_role("button", name="Disconnect").click()
            panel.get_by_role("button", name="Remove", exact=True).click()
            expect(panel.get_by_text("Disconnected on this computer.")).to_be_visible()
            panel.get_by_role("button", name="Back to work").click()
            expect(page.get_by_text("No file chosen")).to_be_visible()

    work_through(monkeypatch, visit)


@pytest.mark.parametrize("registered", [True, False])
def test_an_offline_page_still_leads_to_the_calendar(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch, registered: bool
) -> None:
    if registered:
        cli("repo", "add", "--as", "client")
    save(monkeypatch)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as page:
        page.get_by_role("button", name="Calendar settings").click()
        expect(page.get_by_role("button", name="Disconnect")).to_be_enabled()
        expect(page.get_by_role("button", name="Reconnect")).to_be_disabled()
        expect(page.get_by_text("To reconnect, run wade ui online.")).to_be_visible()

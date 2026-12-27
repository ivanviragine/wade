"""The cockpit's private link grants access to one tab, including reloads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from playwright.sync_api import expect

from tests.integration import test_daily
from tests.integration.test_cockpit_actions import browser
from wade.services.cockpit_server import CockpitServer

project = test_daily.project


def test_reload_keeps_access_without_saving_the_bearer_in_web_storage(
    project: Path, tab: Any
) -> None:
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Offline")
        assert web.url == ui.origin + "/"
        assert web.evaluate(
            "key => !JSON.stringify([sessionStorage, localStorage, history.state]).includes(key)",
            ui.token,
        )
        web.reload()
        expect(web.locator("#fresh")).to_contain_text("Offline")
        # The same browser profile and the visible address alone grant no access.
        other = web.context.new_page()
        other.goto(web.url)
        expect(other.locator("#view")).to_contain_text("Open the private link")
        other.close()


def test_unreadable_reload_data_requires_the_private_link(project: Path, tab: Any) -> None:
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Offline")
        web.evaluate(
            """key => {
              const saved = sessionStorage.getItem("wade-link");
              sessionStorage.setItem("wade-link", (saved[0] === "A" ? "B" : "A") + saved.slice(1));
              sessionStorage.setItem("wade", key); // Ignore the former plaintext copy.
            }""",
            ui.token,
        )
        web.reload()
        expect(web.locator("#view")).to_contain_text("Open the private link")
        assert web.evaluate("""() => !sessionStorage.getItem("wade")""")
        # Pasting the original link in the same tab only changes its fragment.
        web.goto(ui.url)
        expect(web.locator("#fresh")).to_contain_text("Offline")
        assert web.url == ui.origin + "/"


def test_a_corrected_link_reopens_the_same_tab_after_a_rejection(project: Path, tab: Any) -> None:
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        # A separate tab starts without credentials. A partial paste gets a real 403.
        other = web.context.new_page()
        other.goto(ui.url[:-3])
        expect(other.locator("#notice")).to_contain_text("current private link")
        other.goto(ui.url)
        expect(other.locator("#fresh")).to_contain_text("Offline")
        assert other.url == ui.origin + "/"
        other.close()


def test_private_link_still_works_if_the_browser_blocks_key_storage(
    project: Path, tab: Any
) -> None:
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.goto("about:blank")
        web.add_init_script("Object.defineProperty(window, 'indexedDB', {value: undefined})")
        web.goto(ui.url)
        expect(web.locator("#fresh")).to_contain_text("Offline")
        web.reload()
        expect(web.locator("#view")).to_contain_text("Open the private link")

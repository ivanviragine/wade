"""A real browser against the real server. Run through scripts/test-browser.sh."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any

import pytest
from playwright.sync_api import Page, expect, sync_playwright

from tests.integration import test_jobs
from wade.services.cockpit_server import CockpitServer

host = test_jobs.host
page = test_jobs.page
start = test_jobs.start
expect.set_options(timeout=30_000)  # A step can include a commit, checks and a review.


@pytest.fixture(scope="session")
def chromium() -> str:
    """Find the installed browser before a test points HOME at its own folder."""
    with sync_playwright() as driver:
        return driver.chromium.executable_path


@contextmanager
def _open(path: str, ui: CockpitServer, *, refusals: int = 0) -> Iterator[Page]:
    # Each thread needs its own Playwright. Fail on any script error or blocked resource.
    with sync_playwright() as driver, driver.chromium.launch(executable_path=path) as app:
        tab = app.new_context(viewport={"width": 1360, "height": 900}).new_page()
        problems: list[str] = []
        tab.on("pageerror", lambda error: problems.append(str(error)))
        # A terminal may not take focus from a half-written answer. Chromium logs that refusal.
        tab.on(
            "console",
            lambda line: (
                problems.append(line.text)
                if line.type == "error" and "focus-without-user-activation" not in line.text
                else None
            ),
        )
        tab.set_default_timeout(20_000)
        tab.goto(ui.url)
        yield tab
        # WADE answers a refusal with its reason. Chromium logs each one as an error too.
        refused = [text for text in problems if "status of 400" in text]
        assert len(refused) == refusals and len(problems) == refusals, problems


@pytest.fixture
def tab(chromium: str) -> Any:
    return partial(_open, chromium)

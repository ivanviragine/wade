"""Work through the page the way a developer does."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.integration import test_daily
from tests.integration.delivery_project import fake_writer
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_delivery import SUBMIT, Host
from tests.integration.test_jobs import _CHILD as CHILD
from tests.integration.test_jobs import Page as Api
from tests.integration.test_jobs import deliver, reload, until
from wade.models.job import Job
from wade.services import jobs, personal
from wade.services.cockpit_server import CockpitServer

project = test_daily.project


def test_start_type_and_finish_a_task_without_leaving_the_page(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(
        host.root,
        monkeypatch,
        f'printf "Ready to write> "\nread -r text\necho "$text" > fix.py\n{SUBMIT} > ../reply\n'
        "exec sleep 120\n",
    )

    def visit(job_id: str) -> None:
        with tab(page.server) as web:
            # The action started before this tab opened. Find it from the strip.
            expect(web).to_have_title("(1) Today · WADE")
            web.get_by_role("button", name="Duplicate retries").first.click()
            panel = web.locator("#job")
            question = panel.get_by_role("group", name="WADE needs your answer")
            expect(question).to_contain_text("wade/42")
            expect(panel.locator("dl")).to_contain_text("claude")
            panel.get_by_role("button", name="Close panel").click()
            assert page.job(job_id)["question"]  # Leaving is not an answer.
            web.reload()
            web.locator("#running button").click()
            question.get_by_role("button", name="Start").click()
            shell = web.frame_locator("#job-screen iframe")
            expect(shell.locator("body")).to_contain_text("Ready to write>")
            shell.locator("body").click()
            web.keyboard.type("typed in the page\n")
            expect(panel.locator("#job-head")).to_contain_text("Published")
            expect(panel).to_contain_text("Ready for review")
            assert web.evaluate("!location.hash && !document.cookie")
            panel.get_by_role("button", name="Finish session").click()
            expect(panel.locator("#job-head")).to_contain_text("Finished")
            panel.get_by_role("button", name="Back to work").click()
            expect(web.locator("#running")).to_be_hidden()

    job = deliver(page, monkeypatch, visit)
    assert job.state == "done"
    assert (host.saved().checkout / "fix.py").read_text() == "typed in the page\n"


def test_two_tasks_run_while_one_waits_and_the_other_is_stopped(
    host: Host, start: Callable[[str], Job], tab: Any
) -> None:
    asking, busy = start("ask"), start("stubborn")
    until(lambda: reload(asking).question and reload(busy).terminal)
    with (
        CockpitServer("client", offline=True, quota=None) as ui,
        browser(ui),
        tab(ui) as web,
    ):
        ui.launches = True  # Without the tracker reads of an online page.
        other = web.context.new_page()
        other.goto(ui.url)
        strip = web.locator("#running button")
        expect(strip).to_have_count(2)
        expect(strip.first).to_contain_text("Waiting for you")
        strip.first.click()
        field = web.get_by_label("What should it do?")
        field.press_sequentially("Keep / what I typed")  # A slash is text here, not a shortcut.
        other.locator("#running button").first.click()
        expect(other.locator("#job")).to_contain_text("Some context")
        web.wait_for_timeout(2500)  # Two polls later the text and focus remain.
        expect(field).to_have_value("Keep / what I typed")
        expect(field).to_be_focused()
        web.get_by_role("button", name="Continue").click()
        for page in (web, other):
            expect(page.locator("#job")).to_contain_text("Finished")
        assert (host.root.parent / "answer").read_text() == "Keep / what I typed"
        web.get_by_role("button", name="Back to work").click()
        expect(strip).to_have_count(1)
        strip.click()
        expect(web.locator("#job-screen iframe")).to_be_visible()
        web.get_by_role("button", name="Stop", exact=True).click()
        web.get_by_role("button", name="Keep running").click()
        assert jobs.live(reload(busy))
        web.get_by_role("button", name="Stop", exact=True).click()
        web.locator("#job .danger").click()
        expect(web.locator("#job-head")).to_contain_text("Stopped")
        expect(web.locator("#job-screen")).to_be_hidden()
    assert reload(busy).state == "stopped"


def test_set_up_a_new_checkout_in_settings(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        jobs,
        "_command",
        lambda job: [sys.executable, str(CHILD), str(job.common), job.id, "real", ""],
    )
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui):
        ui.attended = ui.hosts = True
        with tab(ui) as web:
            web.get_by_role("button", name="Set up a project").click()
            web.get_by_label("Base branch").fill("integration")
            web.get_by_role("button", name="Review changes").click()
            web.get_by_role("button", name="Continue").click()
            panel = web.locator("#job")
            expect(panel.locator("dl")).to_contain_text("base_branch: integration")
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel).to_contain_text("Local settings unchanged")
            panel.get_by_role("button", name="Back to work").click()
            # A declined approval keeps the draft.
            web.get_by_role("button", name="Continue").click()
            panel.get_by_role("button", name="Yes").click()
            expect(panel).to_be_hidden()
            expect(web.locator(".settings-feedback")).to_contain_text("Settings confirmed")
            assert "integration" in (project / ".wade.yml").read_text()
            web.get_by_label("Project alias").fill("demo")
            web.get_by_role("button", name="Register project").click()
            expect(panel.locator("dl")).to_contain_text("demo")
            panel.get_by_role("button", name="Apply").click()
            expect(web.locator(".settings-feedback")).to_contain_text("Personal setup saved")
    assert personal.by_alias("demo").root == project

"""Reading code, text and CI failures without leaving the page."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from playwright.sync_api import expect

from tests.browser.test_workflow import work_through
from tests.integration import test_daily, test_delivery_status, test_pr_coordination
from tests.integration.delivery_project import fake_writer
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git
from tests.integration.test_delivery import SUBMIT
from tests.integration.test_plan_publication import tracker
from tests.integration.test_pr_coordination import GitHub, deliver
from tests.integration.test_reading import Checks
from tests.integration.test_work_page import live_view
from wade.services import editors
from wade.services.cockpit_server import CockpitServer

site = test_pr_coordination.site
project = test_daily.project


def test_read_local_changes_and_open_the_folder(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "kept.py").write_text("one\ntwo\nthree\n")
    git("add", ".")
    git("commit", "-qm", "Start")
    cli("repo", "add", "--as", "client")
    (project / "kept.py").write_text("one\n<b>2</b>\nthree\n")
    (project / "new.py").write_text("fresh\n")
    opened = Mock()
    monkeypatch.setattr(editors, "subprocess", Mock(Popen=opened))
    found = {"code": ("VS Code", ["code"]), "zed": ("Zed", ["zed"])}
    monkeypatch.setattr(editors, "_installed", lambda: found)
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.locator(".work", has_text="Uncommitted changes").click()
        web.get_by_text("2 changed paths").click()
        kept = web.locator(".file-line", has_text="kept.py")
        kept.locator("summary").click()
        expect(kept.locator(".removed")).to_have_text("2Removed: two")
        expect(kept.locator(".added .line")).to_have_text("Added: <b>2</b>")
        expect(kept.locator("tr").last).to_have_text("33three")
        added = web.locator(".file-line", has_text="new.py")
        added.locator("summary").focus()
        web.keyboard.press("Enter")
        expect(added.locator(".added")).to_have_count(1)

        web.get_by_role("button", name="Open in VS Code").click()
        expect(web.get_by_text("Opened in VS Code.")).to_be_visible()
        web.get_by_label("Editor").select_option("zed")
        expect(web.get_by_text("Opened in Zed.")).to_be_visible()
        assert opened.call_args.args[0] == ["zed", str(project)]
        web.reload()
        web.get_by_role("button", name="Open in Zed").wait_for()


def test_a_task_reads_like_it_does_in_its_tracker(
    host: Any, page: Any, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.github_view(host, monkeypatch)
    body = "## Why\nRetries run **twice**.\nSee `retry.py`.\n\n- [ ] One retry\n\n"
    body += "<img src=x onerror=alert(1)>"
    tracker(host).create_task("Keep one retry", body, [])

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Tasks", exact=True).click()
            web.locator(".list .work", has_text="Keep one retry").click()
            text = web.locator(".rich")
            expect(text.get_by_role("heading", name="Why")).to_be_visible()
            expect(text.locator("strong")).to_have_text("twice")
            expect(text.locator("code")).to_have_text("retry.py")
            expect(text.locator("li")).to_have_text("☐ One retry")
            expect(text.locator("img")).to_have_count(0)

    work_through(monkeypatch, visit)


def test_a_failed_check_is_read_and_fixed_from_the_page(
    site: GitHub, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    first = deliver(site, monkeypatch)
    ran = Checks(monkeypatch)
    site.ci, ran.failed = "FAILURE", {site.head: ["tests", "vercel"]}
    live_view(site, monkeypatch)
    fake_writer(site.host.root, monkeypatch, f"echo better > fix.py\n{SUBMIT} > ../second\n")

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="See what failed").click()
            checks = web.locator(".failed-check")
            expect(checks).to_have_count(2)
            expect(checks.first.locator(".log")).to_contain_text("$ ./scripts/test.sh")
            expect(checks.first.locator(".log")).to_contain_text("FAILED test_retry.py")
            changed = web.locator(".file-line", has_text="fix.py")
            changed.locator("summary").click()
            expect(changed.locator(".added .line")).to_contain_text("fix")
            # Reading GitHub again must not close what someone reads.
            changed.evaluate("node => { node.dataset.kept = ''; }")
            with web.expect_response("**/api/guide"):
                web.get_by_role("button", name="Check again").click()
            expect(web.locator("[data-kept] .added")).to_be_visible()

            web.get_by_role("button", name="Fix CI").click()
            panel = web.locator("#job")
            expect(panel.locator(".outline ol > li", has_text="Write")).to_contain_text("Claude")
            expect(panel.locator(".outline")).not_to_contain_text("Pull request")
            panel.get_by_text("Every detail").click()
            expect(panel).to_contain_text("tests failed")
            site.ci, ran.failed = "SUCCESS", {}
            panel.locator(".question .primary").click()
            expect(web.locator("#toast")).to_contain_text("Fix CI · Finished")

    work_through(monkeypatch, visit)
    assert site.host.saved().id != first.id

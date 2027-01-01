"""Work through the page the way a developer does."""

from __future__ import annotations

import re
import shlex
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from playwright.sync_api import expect

from tests.integration import (
    test_adopt,
    test_daily,
    test_delivery,
    test_delivery_status,
    test_linked_sessions,
    test_planning,
    test_pr_coordination,
    test_work_page,
)
from tests.integration.delivery_project import PASS, fake_writer
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_cockpit_plans import PAIR
from tests.integration.test_delivery import SUBMIT, Host, response
from tests.integration.test_feedback import Conversations, point
from tests.integration.test_jobs import _CHILD as CHILD
from tests.integration.test_jobs import Page as Api
from tests.integration.test_jobs import deliver, reload, until
from tests.integration.test_plan_publication import tracker
from tests.integration.test_pr_coordination import GitHub
from wade.config.recipes import parse_settings
from wade.models.job import Job
from wade.providers import delivery as github
from wade.services import approval, job_worker, jobs, personal
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import records
from wade.utils.http import HTTPClient

project = test_daily.project
source = test_adopt.source
site = test_pr_coordination.site
talk = test_work_page.talk
_CONFIRM = approval.confirm_action


def test_start_type_and_finish_a_task_without_leaving_the_page(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(
        host.root,
        monkeypatch,
        'printf "Update available. Type 2 to skip> "\nread -r choice\n[ "$choice" = 2 ] || exit 1\n'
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
            panel.get_by_role("button", name="Hide panel").click()
            assert page.job(job_id)["question"]  # Leaving is not an answer.
            web.reload()
            web.locator("#running button").click()
            question.get_by_role("button", name="Start").click()
            shell = web.frame_locator("#job-screen iframe")
            expect(panel.get_by_text("Live terminal")).to_be_visible()
            expect(shell.locator("body")).to_contain_text("Update available")
            expect(panel.locator("#job-commands")).to_contain_text("WADE parks the work")
            expect(panel.locator("#job-commands button .icon")).to_have_count(0)
            shell.locator("body").click()
            web.keyboard.press("2")
            web.keyboard.press("Enter")
            expect(shell.locator("body")).to_contain_text("Ready to write>")
            shell.locator("body").click()
            web.keyboard.type("typed in the page\n")
            expect(panel.locator("#job-head")).to_contain_text("Published")
            expect(panel).to_contain_text("Ready for review")
            expect(panel.locator("#job-commands")).to_contain_text("lets WADE continue")
            assert web.evaluate("!location.hash && !document.cookie")
            panel.get_by_role("button", name="Finish session").click()
            expect(web.locator("#toast")).to_contain_text("Finished")
            expect(panel).to_be_hidden()
            expect(web.locator("#running")).to_be_hidden()

    job = deliver(page, monkeypatch, visit)
    assert job.state == "done"
    assert (host.saved().checkout / "fix.py").read_text() == "typed in the page\n"


def test_paused_work_keeps_its_reason_on_screen(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, "echo first > fix.py\n")  # It never submits.

    def visit(job_id: str) -> None:
        with tab(page.server) as web:
            web.locator("#running button").click()
            panel = web.locator("#job")
            panel.get_by_role("button", name="Start").click()
            expect(panel.locator("#job-head")).to_contain_text("Paused")
            assert not page.job(job_id)["live"]
            expect(panel.locator("#job-message .callout")).to_contain_text("wade resume")
            web.wait_for_timeout(1500)  # Another poll later it is still there.
            expect(panel.locator("#job-message .callout")).to_be_visible()
            expect(web.locator("#toast")).to_be_hidden()
            panel.get_by_role("button", name="Back to work").click()
            expect(panel).to_be_hidden()

    job = deliver(page, monkeypatch, visit)
    assert job.state == "done" and job.unfinished and host.saved().phase == "parked"


def test_a_new_question_with_the_same_words_drops_the_previous_draft(
    host: Host, start: Callable[[str], Job], tab: Any
) -> None:
    job = start("ask_twice")
    first = until(lambda: reload(job).question)
    with (
        CockpitServer("client", offline=True, quota=None) as ui,
        browser(ui),
        tab(ui) as web,
    ):
        ui.launches = True
        other = web.context.new_page()
        other.goto(ui.url)
        for page in (web, other):
            page.locator("#running button").first.click()
        field = web.get_by_label("What should it do?")
        field.fill("Temporary draft")
        web.reload()
        expect(field).to_have_value("")
        field.fill("Private draft")
        other.get_by_label("What should it do?").fill("First answer")
        other.get_by_role("button", name="Continue").click()
        until(lambda: (q := reload(job).question) and q.id != first.id)
        expect(field).to_have_value("")
        web.keyboard.press("Escape")
        web.locator("#running button").first.click()
        expect(field).to_have_value("")
        field.fill("Second answer")
        web.get_by_role("button", name="Continue").click()
        expect(web.locator("#toast")).to_contain_text("Finished")
        assert (host.root.parent / "answer").read_text() == "Second answer"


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
        other_field = other.get_by_label("What should it do?")
        expect(other_field).to_have_value("")
        other_field.fill("A different answer")
        web.keyboard.press("Escape")
        expect(web.locator("#job")).to_be_hidden()
        strip.first.click()
        expect(field).to_have_value("Keep / what I typed")
        hide = web.get_by_role("button", name="Hide panel")
        hide.click()
        strip.last.click()
        expect(web.locator("#job-screen iframe")).to_be_visible()
        expect(web.locator("#job-commands")).to_contain_text("Hide panel keeps it running")
        terminal = reload(busy).terminal
        assert terminal
        hide.click()
        strip.first.click()
        expect(field).to_have_value("Keep / what I typed")
        assert not (host.root.parent / "answer").exists()
        web.get_by_role("button", name="Continue").click()
        for page in (web, other):  # Nobody has to close a panel that has nothing left to ask.
            expect(page.locator("#toast")).to_contain_text("Finished")
            expect(page.locator("#job")).to_be_hidden()
        expect(other_field).to_have_count(0)
        assert (host.root.parent / "answer").read_text() == "Keep / what I typed"
        expect(strip).to_have_count(1)
        strip.click()
        expect(web.locator("#job-screen iframe")).to_be_visible()
        assert reload(busy).terminal == terminal
        web.get_by_role("button", name="Stop", exact=True).click()
        web.get_by_role("button", name="Keep running").click()
        assert jobs.live(reload(busy))
        web.get_by_role("button", name="Stop", exact=True).click()
        web.locator("#job .danger").click()
        expect(web.locator("#toast")).to_contain_text("Stopped")
        expect(web.locator("#job")).to_be_hidden()
    assert reload(busy).state == "stopped"


def work_through(monkeypatch: pytest.MonkeyPatch, visit: Callable[[CockpitServer], None]) -> None:
    """One visit on another thread. Its actions need this one, where the fixtures apply."""
    monkeypatch.setattr(approval, "confirm_action", _CONFIRM)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    commons = [personal.by_alias("client").common_dir, Path.home()]
    problems: list[BaseException] = []

    def visitor(ui: CockpitServer) -> None:
        try:
            visit(ui)
        except BaseException as exc:
            problems.append(exc)
            for job in jobs.history(commons):
                if jobs.live(job):
                    jobs.request(job, "stop")

    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui):
        ui.launches = True
        thread = threading.Thread(target=visitor, args=(ui,))
        thread.start()
        while thread.is_alive():
            for job in jobs.history(commons):
                if job.state == "starting":
                    job_worker.main(str(job.common), job.id)
            thread.join(0.1)
        if problems:
            raise problems[0]


def test_a_task_page_guides_the_published_pr_to_its_merge(
    site: GitHub, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    test_pr_coordination.deliver(site, monkeypatch)

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            expect(web.get_by_role("heading", level=1)).to_contain_text("Duplicate retries")
            steps = web.locator(".steps > li")
            expect(steps.filter(has_text="PR review")).to_contain_text("Waiting for codex")
            expect(steps.filter(has_text="Merge")).to_have_class("is-next")
            # The tool that wrote the work stands beside its stage, its facts and the title.
            for place in (".steps > li:has-text('Write')", ".work-head", ".rail dl"):
                expect(web.locator(f"{place} [data-tool=claude]")).to_have_count(1)
            expect(web.locator(".lead-panel h2")).to_have_text("Waiting for codex")
            expect(web.locator("#view")).to_contain_text("Keep one retry per call.")
            expect(web.locator(".file-line")).to_contain_text("fix.py")
            expect(web.get_by_role("button", name="Merge")).to_be_hidden()
            # The page has its own address. The private link never comes back into it.
            assert "#/work/" in web.url and ui.token not in web.url
            web.reload()
            expect(steps.filter(has_text="Pull request")).to_contain_text("#107")
            web.get_by_role("link", name="Today").click()
            expect(web.get_by_role("heading", level=1)).to_have_text("Today")
            web.go_back()
            site.codex(site.head)
            web.get_by_role("button", name="Check again").click()
            expect(steps.filter(has_text="Merge")).to_contain_text("Ready to merge")
            web.get_by_role("button", name="Merge").click()
            panel = web.locator("#job")
            expect(panel).to_contain_text("What this action will do")
            expect(panel.locator("#job-head .by-tool")).to_have_count(0)  # No AI merges.
            expect(panel.locator("dl")).to_contain_text("Passed")
            # Show the affected task with the merge choice. Keep exact commits one click away.
            asked = panel.locator(".question > .ask")
            expect(asked).to_have_text("Merge PR #107 into integration? Refs markdown:42.")
            exact = panel.get_by_text("https://github.com/example/test/pull/107 at")
            expect(exact).to_be_hidden()
            panel.get_by_text("Exact details").click()
            expect(exact).to_contain_text(site.head)
            panel.get_by_role("button", name="Merge").click()
            expect(panel).to_contain_text("Remove clean task checkout")
            panel.get_by_role("button", name="No").click()
            expect(web.locator("#toast")).to_contain_text("Kept the local checkout")
            expect(panel).to_be_hidden()
            # The finished action refreshes the page by itself.
            expect(steps.filter(has_text="Clean up")).to_have_class("is-waiting")
            expect(web.get_by_role("button", name="Clean up")).to_be_visible()
            expect(web.locator("#view")).to_contain_text("Finished")

    work_through(monkeypatch, visit)
    assert site.host.pull["state"] == "MERGED" and site.host.saved().checkout.exists()


def test_continue_a_saved_session_from_its_task(
    site: GitHub, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)
    run = test_pr_coordination.deliver(site, monkeypatch)
    [writer] = [attempt for attempt in run.attempts if attempt.stage == "writer"]
    wrote = test_linked_sessions.claude(run.checkout, writer.started)
    other = test_linked_sessions.codex(run.checkout, datetime.now(UTC))
    fake_writer(site.host.root, monkeypatch, 'printf "Welcome back to $2"\nexec sleep 60\n')

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            panel = web.locator(".ai-sessions")
            found = panel.locator(".ai-session")
            expect(found).to_have_count(2)
            # Codex is not installed here, so its session has an ID and nothing to click.
            expect(found.first).to_contain_text(other)
            expect(found.first.locator("[data-tool=codex]")).to_have_count(1)
            expect(found.first.get_by_role("button", name="Continue")).to_have_count(0)
            expect(found.last).to_contain_text("Claude Code")
            expect(found.last).to_contain_text("Write")
            expect(found.last.locator(".session-id")).to_have_text(wrote)
            web.context.grant_permissions(["clipboard-read", "clipboard-write"])
            found.last.get_by_role("button", name="Copy command").click()
            copied = web.evaluate("navigator.clipboard.readText()")
            assert copied == f"cd -- {run.checkout} && claude --resume {wrote}"
            web.set_viewport_size({"width": 375, "height": 760})
            assert web.evaluate("document.documentElement.scrollWidth <= innerWidth")
            web.set_viewport_size({"width": 1360, "height": 900})
            found.last.get_by_role("button", name="Continue").click()
            job = web.locator("#job")
            expect(job.locator("#job-head .by-tool")).to_contain_text("Claude Code")
            shell = web.frame_locator("#job-screen iframe").locator("body")
            expect(shell).to_contain_text("Welcome back to " + wrote[:8])
            job.get_by_role("button", name="Close session").click()
            expect(web.locator("#toast")).to_contain_text("Session closed")
            expect(panel).to_be_visible()
            web.get_by_role("button", name="Tasks", exact=True).click()
            web.locator(".list .work", has_text="Duplicate retries").click()
            expect(web.locator(".task-layout .ai-session")).to_have_count(2)

    work_through(monkeypatch, visit)


def test_plan_a_task_then_build_and_merge_it(
    site: GitHub, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    review = "\nrecipes:\n  defaults:\n    pr_review: {runner: github, bots: [codex]}\n"
    test_delivery.change_base(host, ".wade.yml", test_delivery.CONFIG + review)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    host.review.side_effect = [response(test_planning.CLEAN), response(PASS)]
    source = test_planning.file(host)
    submit = f'{SUBMIT} --plan - < "{source}"\nexec sleep 60'
    test_planning.planner(host, monkeypatch, submit)

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            panel = web.locator("#job")
            title = web.get_by_role("heading", level=1)
            web.get_by_role("button", name="Duplicate retries").first.click()
            web.get_by_role("button", name="Plan first").click()
            expect(title).to_have_text("New plan")
            expect(web.locator(".plan-form")).to_contain_text("Duplicate retries")
            web.get_by_role("button", name="Plan", exact=True).click()
            panel.get_by_role("button", name="Plan", exact=True).click()
            expect(web.locator("#job-screen iframe")).to_be_visible()
            panel.get_by_role("button", name="Finish session").click()
            expect(web.locator("#toast")).to_contain_text("Plan reviewed.")
            expect(panel).to_be_hidden()
            web.wait_for_url("**/#/plan/client/**")
            # The task already exists, so nothing needs to be published first.
            expect(web.locator("#view")).to_contain_text("#107" if host.pull else "Ready")
            web.get_by_role("button", name="Start implementation").click()
            panel.get_by_role("button", name="Start", exact=True).click()
            expect(web.locator("#toast")).to_contain_text("Ready for review")
            expect(panel).to_be_hidden()
            # Planning has a folder of its own. Its session still belongs to the task.
            [plan] = records.plans(personal.by_alias("client").common_dir)
            [planner] = [attempt for attempt in plan.attempts if attempt.stage == "planner"]
            planned = test_linked_sessions.claude(plan.checkout, planner.started)
            web.get_by_role("button", name="Today").click()
            web.get_by_role("button", name="Duplicate retries").first.click()
            session = web.locator(".ai-session", has_text=planned)
            expect(session.locator(".tag")).to_have_text("Plan")
            site.codex(site.head)
            steps = web.locator(".steps > li")
            web.get_by_role("button", name="Check again").click()
            expect(steps.filter(has_text="Merge")).to_contain_text("Ready to merge")
            web.get_by_role("button", name="Merge").click()
            panel.get_by_role("button", name="Merge").click()
            panel.get_by_role("button", name="Remove").click()
            expect(web.locator("#toast")).to_contain_text("Finished")

    work_through(monkeypatch, visit)
    assert host.pull["state"] == "MERGED"


def test_write_edit_and_publish_a_plan(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            panel = web.locator("#job")
            web.get_by_role("button", name="Plans", exact=True).click()
            expect(web.locator("#view")).to_contain_text("No plans yet")
            web.get_by_role("button", name="New plan").click()
            web.get_by_label("What should this accomplish?").fill("Safer retries")
            web.get_by_text("Use a plan you already have").click()
            web.get_by_label("Plan", exact=False).last.fill(PAIR)
            web.get_by_role("button", name="Refresh", exact=True).click()
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(web.get_by_label("What should this accomplish?")).to_have_value("Safer retries")
            web.get_by_role("button", name="Plan", exact=True).click()
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel).to_be_hidden()
            leaving = "dispatchEvent(new Event('beforeunload', {cancelable: true}))"
            assert not web.evaluate(leaving)  # Declined, so the brief is still unsent.
            web.get_by_role("button", name="Plan", exact=True).click()
            panel.get_by_role("button", name="Plan", exact=True).click()
            expect(web.locator("#toast")).to_contain_text("Plan reviewed.")
            expect(panel).to_be_hidden()
            expect(web.get_by_role("heading", level=1)).to_have_text("Safer retries")
            other = web.context.new_page()  # A second tab edits the same version.
            other.goto(ui.url)
            other.get_by_role("button", name="Plans", exact=True).click()
            other.get_by_role("button", name="Safer retries").click()
            for shown, note in ((web, "Checked twice"), (other, "Written elsewhere")):
                shown.get_by_role("button", name="Edit this plan").click()
                shown.get_by_label("Note for the reviewers").fill(note)
            other.get_by_label("Estimate").first.select_option("complex")
            field = web.get_by_label("Plan for Bound retries")
            field.fill(field.input_value().replace("a cap", "a strict cap"))
            web.get_by_role("button", name="Review these changes").click()
            panel.get_by_role("button", name="Yes").click()  # The recipe has only one round.
            expect(web.locator("#toast")).to_contain_text("Plan reviewed.")
            expect(panel).to_be_hidden()
            web.get_by_text("Full plan").first.click()
            expect(web.locator(".plan-text").first).to_contain_text("a strict cap")
            # A refused edit comes back beside the plan, even though the action saved a new version.
            [plan] = records.plans(host.root / ".git")
            stray = plan.checkout / "stray.py"
            stray.write_text("change\n")
            web.get_by_role("button", name="Edit this plan").click()
            field.fill(field.input_value().replace("a strict cap", "no cap"))
            web.get_by_role("button", name="Review these changes").click()
            expect(panel).to_contain_text("The planning checkout changed.")
            stray.unlink()
            panel.get_by_role("button", name="Open plan").click()
            web.get_by_role("button", name="Discard my earlier text").click()
            expect(web.locator("#view")).not_to_contain_text("changed while you were editing")
            expect(web.locator(".plan-text").first).to_contain_text("a strict cap")
            other.get_by_role("button", name="Refresh", exact=True).click()
            expect(other.locator("#view")).to_contain_text("changed while you were editing")
            assert not other.evaluate(leaving) and web.evaluate(leaving)
            other.get_by_text("Note", exact=True).click()
            expect(other.locator("#view")).to_contain_text("Written elsewhere")
            other.get_by_text("Estimates", exact=True).click()
            expect(other.locator("#view")).to_contain_text("· Complex")
            # The saved note stays unless someone changes it.
            other.get_by_role("button", name="Edit this plan").click()
            expect(other.get_by_label("Note for the reviewers")).to_have_value("Checked twice")
            other.get_by_role("button", name="Plans", exact=True).click()
            row = other.locator("#view .list button")
            expect(row).to_contain_text("Ready")
            web.get_by_role("button", name="Create tasks").click()
            expect(row).to_contain_text("Waiting for you")
            other.close()
            panel.get_by_role("button", name="Create").click()
            expect(web.locator("#toast")).to_contain_text("Tasks created")
            expect(panel).to_be_hidden()
            expect(web.locator("#view")).to_contain_text("Start after")
            expect(web.get_by_role("button", name="Start implementation")).to_have_count(2)

    work_through(monkeypatch, visit)
    assert len(tracker(host).list_tasks()) == 4


def test_write_a_task_and_choose_how_to_start_it(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github, "find", lambda *_: None)
    labels = ["planned-model:opus", "complexity:easy", "bug", "docs", "later"]
    tracker(host).create_task("Trim the log", "Keep one week.", labels)

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            panel = web.locator("#job")
            title = web.get_by_role("heading", level=1)
            web.get_by_role("button", name="Tasks", exact=True).click()
            rows = web.locator(".list .work")
            expect(rows.first).to_be_visible()
            # Only labels that say something about the work, and only a few of them.
            row = rows.filter(has_text="Trim the log")
            expect(row).to_contain_text("Easy")
            expect(row).to_contain_text("+1")
            expect(row).not_to_contain_text("planned-model")
            web.get_by_label("Filter this list").fill("nothing like this")
            expect(web.locator("#view")).to_contain_text("None of these tasks match")
            web.get_by_label("Filter this list").fill("")
            web.get_by_role("button", name="New task").click()
            web.get_by_label("Title").fill("Explain retries")
            web.get_by_label("Description").fill("Say why a timeout is tried again.")
            # Labels that other tasks use are one click away. Any other can be typed.
            web.get_by_role("button", name="complexity:easy").click()
            expect(web.get_by_label("Labels")).to_have_value("complexity:easy")
            web.get_by_role("button", name="Refresh", exact=True).click()
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(web.get_by_label("Title")).to_have_value("Explain retries")
            web.get_by_role("button", name="Create task").click()
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel).to_be_hidden()
            expect(web.locator("#view")).to_contain_text("No tracker changes")
            web.get_by_role("button", name="Create task").click()
            expect(panel.locator("dl")).to_contain_text("Say why a timeout is tried again.")
            # Nothing typed now could reach the running action, so its form waits.
            panel.get_by_role("button", name="Hide panel").click()
            expect(web.get_by_label("Title")).to_be_disabled()
            web.locator("#view").get_by_role("button", name="Open", exact=True).click()
            panel.get_by_role("button", name="Create", exact=True).click()
            expect(web.locator("#toast")).to_contain_text("Created #")
            expect(panel).to_be_hidden()
            expect(title).to_have_text("Explain retries")
            web.wait_for_url("**/#/task/client/**")
            web.reload()
            expect(title).to_have_text("Explain retries")
            web.get_by_text("Recipe and optional actions").click()
            recipe = web.get_by_label("Recipe")
            expect(recipe).to_have_value("quick-fix")
            recipe.select_option("feature")
            web.get_by_label("Use the task as it is and skip planning").check()
            expect(recipe).to_have_value("feature")
            web.get_by_role("button", name="Refresh", exact=True).click()
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(web.get_by_label("Use the task as it is")).to_be_checked()
            web.set_viewport_size({"width": 390, "height": 844})
            web.get_by_role("button", name="Start task").click()
            expect(panel).to_contain_text("Start feature on wade/")
            expect(panel.locator("dl")).to_contain_text("work from the brief")
            expect(panel.get_by_role("button", name="No", exact=True)).to_be_in_viewport()
            web.keyboard.press("Escape")
            expect(
                web.locator("#view").get_by_role("button", name="Answer", exact=True)
            ).to_be_focused()
            expect(web.locator("#running")).to_contain_text("Waiting for launch approval")
            expect(web.locator("#view")).to_contain_text("Waiting for launch approval")
            expect(web.locator("#view")).not_to_contain_text("already working")
            expect(web.locator("#view")).not_to_contain_text("false")
            web.locator("#view").get_by_role("button", name="Answer", exact=True).click()
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel).to_be_hidden()
            expect(web.locator("#toast strong")).to_contain_text("Launch declined")
            expect(web.locator("#toast > .icon")).to_have_count(0)
            expect(web.locator("#view")).to_contain_text("Last launch declined")
            expect(web.get_by_role("button", name="Start task")).to_be_focused()
            web.get_by_role("button", name="Plan first").click()
            expect(title).to_have_text("New plan")
            expect(web.locator(".plan-form")).to_contain_text("Explain retries")

    work_through(monkeypatch, visit)
    assert len(tracker(host).list_tasks()) == 4


def test_link_and_delivery_offer_their_own_trackers(source: Host, page: Api, tab: Any) -> None:
    # The same number exists on both trackers. Keep their choices separate on the same page.
    personal_file = source.root / "personal.md"
    personal_file.write_text("## #42 Original title\n")
    test_daily.cli(
        "repo", "add", "--as", "client", "--provider", "markdown", "--tasks-file", "personal.md"
    )
    with tab(page.server) as web:
        web.get_by_role("button", name="manual").first.click()
        link = web.get_by_label("Task ID", exact=True)
        expect(link.locator("option[value='42']")).to_contain_text("Original title")
        personal_file.write_text("## #42 Personal task\n")
        web.get_by_role("button", name="Refresh", exact=True).click()
        expect(link.locator("option[value='42']")).to_contain_text("Personal task")
        link.select_option("42")
        expect(link.locator("option:checked")).to_contain_text("Personal task")
        web.get_by_role("button", name="Deliver this work").click()
        web.get_by_text("Use another task or title").click()
        existing = web.get_by_label("Existing task")
        expect(existing.locator("option[value='42']")).to_contain_text("Duplicate retries")
        web.get_by_role("button", name="Link task").click()
        web.get_by_role("button", name="Refresh view").click()
        expect(web.get_by_role("heading", level=1)).to_contain_text("Personal task")


def test_deliver_work_that_started_outside_wade(
    source: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            panel = web.locator("#job")
            web.get_by_role("button", name="manual").first.click()
            web.get_by_role("button", name="Deliver this work").click()
            form = web.locator(".follow-up")
            expect(form).to_contain_text("1 changed file")
            expect(form).to_contain_text("New task in")
            web.get_by_text("Use another task or title").click()
            # The open tasks are listed. Any other ID can still be typed.
            existing = web.get_by_label("Existing task")
            expect(existing.locator("option[value='42']")).to_have_count(1)
            existing.select_option(label="Other task ID…")
            existing.fill("9999")
            web.get_by_role("button", name="Deliver this work").click()
            expect(form).to_contain_text("Update the proposal to use the task")
            web.get_by_role("button", name="Update").click()
            # A wrong ID never blocks the form that would replace it.
            expect(web.get_by_role("button", name="Deliver this work")).to_have_count(0)
            existing = web.get_by_label("Existing task")
            expect(existing.locator("option[value='42']")).to_have_count(1)
            existing.select_option("42")
            web.get_by_role("button", name="Update").click()
            expect(form).to_contain_text("Duplicate retries")
            web.get_by_role("button", name="Deliver this work").click()
            expect(panel).to_contain_text("Start a writer only for repairs")
            expect(panel.locator("dl")).to_contain_text("fix.py")
            panel.get_by_role("button", name="Start", exact=True).click()
            expect(panel).to_contain_text("Ready for review")

    work_through(monkeypatch, visit)
    assert (source.root / "fix.py").read_text() == "first\n"
    assert source.pull["state"] == "OPEN"


def test_ask_ask_and_answer_it_in_the_page(
    host: Host, page: Api, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = Path.home() / "seen"
    fake_writer(
        host.root,
        monkeypatch,
        f'printf "%s\\n" "$@" > {shlex.quote(str(seen))}\nprintf "Start with 42> "\n'
        'read -r text\nprintf "Noted: %s\\n" "$text"\nexec sleep 120\n',
    )

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            panel = web.locator("#job")
            web.evaluate("location.hash = '/ask'")
            web.get_by_label("Your question").fill("What can I finish before lunch?")
            web.get_by_text("Assistant · Claude Code").click()
            web.get_by_label("Model ID").select_option("claude-opus-5.6")
            web.get_by_role("button", name="Save as default").click()
            panel.get_by_role("button", name="Yes").click()
            expect(web.locator("#toast")).to_contain_text("Saved your default assistant.")
            expect(panel).to_be_hidden()
            expect(web.get_by_label("Model ID")).to_have_value("claude-opus-5.6")
            expect(web.get_by_label("Your question")).to_have_value(
                "What can I finish before lunch?"
            )
            web.get_by_role("button", name="Start terminal", exact=True).click()
            expect(panel.locator("dl")).to_contain_text("before lunch?")
            shell = web.frame_locator("#job-screen iframe")
            expect(shell.locator("body")).to_contain_text("Start with 42>")
            assert not panel.evaluate("node => node.matches(':modal')")
            assert web.evaluate(
                "document.querySelector('main').getBoundingClientRect().right <= "
                "document.querySelector('#job').getBoundingClientRect().left"
            )
            shell.locator("body").click()
            web.keyboard.type("why that one\n")
            expect(shell.locator("body")).to_contain_text("Noted: why that one")
            # The next question can wait here while this conversation runs.
            panel.get_by_role("button", name="Hide panel").click()
            web.get_by_label("Your question").fill("And after lunch?")
            web.locator("#running").get_by_role("button").click()
            panel.get_by_role("button", name="Close session").click()
            expect(web.locator("#toast")).to_contain_text("Conversation ended.")
            expect(panel).to_be_hidden()
            expect(web.get_by_label("Your question")).to_have_value("And after lunch?")

    work_through(monkeypatch, visit)
    asked = seen.read_text()
    assert "before lunch?" in asked and "ask --json" in asked and "opus" in asked


def test_task_id_survives_duplicate_titles_and_has_a_copy_action(
    host: Host, page: Api, tab: Any
) -> None:
    file = host.root / "ISSUES.md"
    file.write_text(file.read_text() + "\n## #77 Duplicate retries\n\nOther task.\n")
    with tab(page.server) as web:
        web.evaluate("""() => Object.defineProperty(navigator, "clipboard", {
            value: {writeText: async text => window.copied = text}
        })""")
        for number in ("42", "77"):
            web.get_by_role("button", name="Tasks", exact=True).click()
            rows = web.locator(".task-line").filter(has_text="Duplicate retries")
            expect(rows).to_have_count(2)
            rows.filter(has_text="#" + number).locator(".work").click()
            header = web.locator(".work-head")
            expect(header).to_contain_text("#" + number)
            header.get_by_role("button", name="Copy ID").click()
            assert web.evaluate("window.copied") == number


def test_snooze_and_restore_a_subtask(host: Host, page: Api, tab: Any) -> None:
    file = host.root / "ISSUES.md"
    file.write_text(file.read_text() + "\n## #77 Smaller retry\n\n<!-- wade\nparent: 42\n-->\n")
    before = file.read_bytes()
    with tab(page.server) as web:
        web.get_by_role("button", name="Tasks", exact=True).click()
        kind = web.get_by_label("Task type", exact=True)
        kind.select_option("is_parent")
        rows = web.locator(".task-line")
        expect(rows.filter(has_text="Duplicate retries")).to_contain_text("Parent")
        kind.select_option("is_subtask")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("Subtask")
        rows.get_by_role("button", name="Snooze").click()
        rows.get_by_role("button", name="For a week").click()
        expect(web.locator("#view")).to_contain_text("None of these tasks match")
        web.reload()
        show = web.get_by_label("Show", exact=True)
        show.select_option("snoozed")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("Snoozed until")
        expect(rows).to_contain_text("Smaller retry")
        rows.get_by_role("button", name="Restore").click()
        expect(web.get_by_text("No snoozed tasks")).to_be_visible()
        show.select_option("open")
        rows.filter(has_text="Smaller retry").locator(".work").click()
        expect(web.locator(".work-head")).to_contain_text("Subtask")
        web.get_by_role("button", name="Snooze").click()
        web.get_by_role("button", name="Until tomorrow").click()
        expect(web.locator(".rail")).to_contain_text("Snoozed until")
    assert before == file.read_bytes()


def test_chat_setup_and_separate_personal_approval(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.models.ask_chat import SetupReply
    from wade.models.cockpit_settings import GitHubAccess

    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    monkeypatch.setattr(
        jobs,
        "_command",
        lambda job: [sys.executable, str(CHILD), str(job.common), job.id, "real", ""],
    )
    test_daily.git("remote", "add", "origin", "https://github.com/acme/client")
    answer = Mock(
        return_value=SetupReply(
            answer="Which tracker does your team use?",
            tracker=None,
            complexity=None,
            recipe=None,
            step=None,
        )
    )
    monkeypatch.setattr("wade.services.ask_chat.consult", answer)
    access = Mock(return_value=GitHubAccess(state="ready", message="You can read acme/client."))
    monkeypatch.setattr("wade.providers.github.inspect_access", access)
    config = project / ".wade.yml"
    defaults = Path.home() / ".wade" / "config.yml"
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui):
        ui.attended = ui.hosts = ui.launches = True
        with tab(ui) as web:
            start = web.get_by_role("button", name="Start setup chat")
            expect(start).to_be_visible()
            assert not answer.called
            start.click()
            chat = web.locator("#chat")
            expect(chat).to_contain_text("Which tracker")
            assert "### Browser setup conversation" in answer.call_args.args[1]
            assert str(project) not in answer.call_args.args[1]
            assert not access.called
            expect(chat.get_by_label("Provider")).to_be_in_viewport()
            chat.get_by_role("button", name="Check GitHub access").click()
            expect(chat).to_contain_text("You can read acme/client.")
            answer.return_value = SetupReply(
                answer="Try ClickUp.", tracker="clickup", step=None, complexity=None, recipe=None
            )
            text = chat.get_by_label("Message WADE about setup")
            text.fill("pk_secret_not_for_chat")
            text.press("Enter")
            assert answer.call_count == 1
            text.fill("Yes, use ClickUp")
            text.press("Enter")
            suggestion = chat.get_by_role("button", name="Use ClickUp in draft")
            expect(suggestion).to_be_visible()
            expect(chat.get_by_label("Provider")).to_have_value("github")
            assert "acme/client" not in answer.call_args.args[1]
            suggestion.click()
            expect(chat.get_by_label("ClickUp API token")).to_be_visible()
            chat.get_by_label("ClickUp API token").fill("pk_temporary_directory_only")
            web.set_viewport_size({"width": 390, "height": 844})
            assert chat.evaluate("node => node.scrollWidth <= node.clientWidth")
            expect(text).to_be_in_viewport()
            answer.return_value = SetupReply(
                answer="Use the private field.",
                step=None,
                tracker=None,
                complexity=None,
                recipe=None,
            )
            chat.get_by_role("button", name="Explain this step").click()
            expect(chat).to_contain_text("Use the private field.")
            assert "pk_temporary" not in answer.call_args.args[1]
            web.set_viewport_size({"width": 1360, "height": 900})
            chat.get_by_label("Provider").select_option("markdown")
            chat.get_by_role("button", name="Review", exact=True).click()
            expect(chat.locator(".settings-diff")).to_contain_text("markdown")
            chat.get_by_role("button", name="Continue").click()
            panel = web.locator("#job")
            expect(panel.locator("dl")).to_contain_text("markdown")
            assert not config.exists() and not defaults.exists()
            panel.get_by_role("button", name="Yes", exact=True).click()
            expect(chat).to_contain_text("Repository saved")
            assert config.exists() and not defaults.exists()
            chat.get_by_role("button", name="Review global default").click()
            expect(panel.locator("dl")).to_contain_text("config.yml")
            panel.get_by_role("button", name="Save", exact=True).click()
            expect(chat).to_contain_text("Saved personal defaults")
            assert "codex" in defaults.read_text()
            chat.get_by_role("button", name="Open Settings").click()
            web.get_by_role("button", name="Personal defaults").click()
            web.get_by_label("Apply to").select_option("local")
            web.get_by_label("ClickUp seconds").fill("22")
            web.get_by_role("button", name="Review personal changes").click()
            expect(panel.locator("dl")).to_contain_text("info/exclude")
            assert not (project / ".wade.local.yml").exists()
            panel.get_by_role("button", name="Save", exact=True).click()
            expect(web.locator(".settings-feedback")).to_contain_text("Saved personal defaults")
            assert "22" in (project / ".wade.local.yml").read_text()
            assert "22" not in config.read_text() and not personal.registry().projects


def test_guided_setup_before_registration(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = shlex.join([sys.executable, "-I", "-m", "wade", "config"])
    fake_writer(
        project,
        monkeypatch,
        'printf "%s\\n" "$@" > ../setup-prompt\n'
        + f"{cli} show --json > ../shown\n"
        + f"echo '{{}}' | {cli} propose - --json > ../proposed\n"
        + 'echo "Draft ready"\nexec sleep 120\n',
    )
    monkeypatch.setattr(
        jobs,
        "_command",
        lambda job: [sys.executable, str(CHILD), str(job.common), job.id, "real", ""],
    )
    config = project / ".wade.yml"
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui):
        ui.attended = ui.hosts = ui.launches = True
        with tab(ui) as web:
            web.get_by_label("Setup model").select_option("claude-opus-5.6")
            web.get_by_role("button", name="Use terminal").click()
            panel = web.locator("#job")
            expect(panel).to_contain_text("claude-opus-5.6")
            assert not (project.parent / "setup-prompt").exists()
            panel.get_by_role("button", name="Start", exact=True).click()
            shell = web.frame_locator("#job-screen iframe")
            expect(shell.locator("body")).to_contain_text("Draft ready")
            prompt = (project.parent / "setup-prompt").read_text()
            assert "config show --json" in prompt and "## Configure a project" in prompt
            assert "opus" in prompt and str(sys.executable) in prompt
            panel.get_by_role("button", name="Finish session").click()
            expect(panel.locator("dl")).to_contain_text("version: 3")
            assert not config.exists()
            panel.get_by_role("button", name="Yes", exact=True).click()
            expect(web.locator("#toast")).to_contain_text("Settings confirmed")
            assert config.is_file() and not personal.registry().projects
            web.reload()
            expect(web.get_by_text("Connect your first repository")).to_be_visible()
            expect(web.get_by_text("Start setup chat")).to_have_count(0)


def test_set_up_a_new_checkout_in_settings(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    inspect = Mock(return_value=({}, "Local tracking available"))
    monkeypatch.setattr("wade.services.prerequisites.inspect", inspect)
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    monkeypatch.setattr(
        jobs,
        "_command",
        lambda job: [sys.executable, str(CHILD), str(job.common), job.id, "real", ""],
    )
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui):
        ui.attended = ui.hosts = True
        # The timeout is refused once.
        with tab(ui, refusals=1) as web:
            web.get_by_role("button", name="Set up a repository").click()
            found = web.locator(".found")
            expect(found).to_contain_text("The supported tool installed here")
            expect(found).to_contain_text("No check commands")
            expect(found).to_contain_text("GitHub Issues")
            web.get_by_role("button", name="Check prerequisites").click()
            expect(web.get_by_text("Local tracking available", exact=False)).to_be_visible()
            inspect.assert_called_once_with(project, ai=AIToolID.CODEX)
            checks = web.get_by_label("Code checks", exact=True)
            found.get_by_role("button", name="Add a check").click()
            expect(checks).to_be_focused()
            checks.fill("./scripts/test.sh")
            expect(found).to_contain_text("1 code check")
            expect(found).not_to_contain_text("No check commands")
            checks.fill("")
            expect(found).to_contain_text("No check commands")
            problem = web.locator(".settings-feedback.problem")
            nav = web.locator("[data-page=settings]")
            expect(nav).to_have_accessible_description("")
            web.get_by_label("Check timeout in seconds").fill("999999999999")
            expect(nav).to_have_accessible_description("Unsaved changes")
            web.get_by_role("button", name="Tasks", exact=True).click()
            expect(nav).to_have_accessible_description("Unsaved changes")
            nav.click()
            web.get_by_role("button", name="Task tracker", exact=True).click()
            web.get_by_role("button", name="Review changes").click()
            expect(problem).to_contain_text("Check timeout — This should be less than or equal to")
            problem.get_by_role("button", name=re.compile("Check timeout")).click()
            timeout = web.get_by_label("Check timeout in seconds")
            expect(timeout).to_be_focused()
            expect(timeout).to_have_value("999999999999")
            timeout.fill("")
            expect(nav).to_have_accessible_description("")
            base = web.get_by_label("Base branch")
            expect(base.locator("option[value='main']")).to_have_count(1)
            base.select_option(label="Other branch…")
            base.fill("integration")
            web.get_by_role("button", name="Review changes").click()
            web.get_by_role("button", name="Continue").click()
            panel = web.locator("#job")
            expect(panel.locator("dl")).to_contain_text("base_branch: integration")
            panel.get_by_role("button", name="No", exact=True).click()
            expect(web.locator(".settings-feedback")).to_contain_text("Local settings unchanged")
            expect(problem).to_have_count(0)
            expect(panel).to_be_hidden()
            # A declined approval keeps the draft.
            web.get_by_role("button", name="Continue").click()
            panel.get_by_role("button", name="Yes").click()
            expect(panel).to_be_hidden()
            expect(web.locator(".settings-feedback")).to_contain_text("Settings confirmed")
            expect(nav).to_have_accessible_description("")
            assert "integration" in (project / ".wade.yml").read_text()
            web.get_by_label("Repository alias").fill("demo")
            expect(
                web.get_by_label("Allow coding assistants to create tasks I approve in chat")
            ).to_have_count(0)
            web.get_by_role("button", name="Register repository").click()
            expect(panel.locator("dl")).to_contain_text("demo")
            panel.get_by_role("button", name="Apply").click()
            expect(web.locator(".settings-feedback")).to_contain_text("Personal setup saved")
    assert personal.by_alias("demo").root == project


def test_choose_a_listed_model_or_type_another(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    offered = [model.id for model in AbstractAITool.get(AIToolID.CODEX).get_models()]
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Set up a repository").click()
        web.get_by_role("button", name="AI & models").click()
        model = web.get_by_label("Complex model", exact=True)
        # The whole catalog is offered, whatever the field already holds.
        expect(model.locator("option")).to_have_count(len(offered) + 2)
        model.select_option(offered[-1])
        expect(web.locator(".editor-state")).to_have_text("Unsaved changes")
        expect(
            web.get_by_label("Complex effort", exact=True).locator("option[value=xhigh]")
        ).to_have_count(1)
        model.select_option(label="Other model ID…")
        web.get_by_label("Complex model", exact=True).fill("gpt-unlisted")
        web.get_by_role("button", name="Task tracker").click()
        web.get_by_role("button", name="AI & models").click()
        expect(web.get_by_label("Complex model", exact=True)).to_have_value("gpt-unlisted")

        # The effort list is the chosen model's own.
        web.get_by_label("Editing models for").select_option("antigravity-cli")
        model, effort = (
            web.get_by_label("Complex model", exact=True),
            web.get_by_label("Complex effort", exact=True),
        )
        model.select_option("gemini-3.1-pro")
        expect(effort.locator("option")).to_have_text(["Tool default", "Low", "High"])
        effort.select_option("low")
        model.select_option("gemini-4-neon")
        expect(effort).to_have_value("low")
        expect(effort.locator("option")).to_have_count(5)
        effort.select_option("xhigh")
        model.select_option("gemini-3.1-pro")
        expect(effort).to_have_value("")  # This model has no extra high.
        model.select_option("")
        expect(effort).to_be_disabled()  # Antigravity CLI writes the effort into the model.
        web.get_by_label("Editing models for").select_option("antigravity")
        expect(web.get_by_label("Complex model", exact=True)).to_be_disabled()


@pytest.mark.parametrize("status_first", [True, False])
def test_choose_a_status_from_the_tracker_list(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch, status_first: bool
) -> None:
    monkeypatch.setattr(
        jobs,
        "_command",
        lambda job: [sys.executable, str(CHILD), str(job.common), job.id, "real", ""],
    )
    monkeypatch.setenv("CLICKUP_API_TOKEN", "not-a-real-token")
    listed = [
        {"status": "open", "type": "open"},
        {"status": "building", "type": "custom"},
        {"status": "qa", "type": "custom"},
    ]
    monkeypatch.setattr(HTTPClient, "get", Mock(return_value={"id": "900", "statuses": listed}))
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        ui.hosts = ui.attended = True
        web.get_by_role("button", name="Set up a repository").click()
        web.get_by_role("button", name="Task tracker").click()
        web.get_by_label("Provider").select_option("clickup")
        web.get_by_role("button", name="Enter IDs manually").click()
        web.get_by_label("Workspace ID").fill("700")
        web.get_by_label("List ID").fill("900")
        web.get_by_role("button", name="Task statuses", exact=True).click()
        web.get_by_role("button", name="Load statuses").click()

        destination = web.get_by_label("In progress destination")
        expect(destination.locator("option[value='building']")).to_have_count(1)
        destination.select_option("building")
        # The rows that follow the mapping show the new default.
        expect(web.get_by_label("Work starts status").locator("option").first).to_have_text(
            "Default · building"
        )
        handoff = web.get_by_label("PR merged status")
        mode = web.get_by_label("PR merged action")
        if status_first:
            handoff.select_option("qa")
            expect(mode).to_have_value("suggest")
            mode.select_option("automatic")
        else:
            mode.select_option("automatic")
            handoff.select_option("qa")
        expect(mode).to_have_value("automatic")
        expect(handoff).to_have_value("qa")
        if status_first:
            # Resetting just the action must keep the custom destination too.
            mode.select_option("")
            expect(mode).to_have_value("suggest")
            expect(handoff).to_have_value("qa")
            mode.select_option("automatic")
        web.get_by_role("button", name="Review changes").click()
        expect(web.locator(".settings-diff")).to_contain_text("mode: automatic")
        expect(web.locator(".settings-diff")).to_contain_text("status: qa")
        web.get_by_role("button", name="Continue").click()
        web.locator("#job").get_by_role("button", name="Yes").click()
        expect(web.locator(".settings-feedback")).to_contain_text("Settings confirmed")
    merged = parse_settings((project / ".wade.yml").read_bytes()).provider.rule("merged")
    assert (merged.mode, merged.status) == ("automatic", "qa")


def test_choose_feedback_without_losing_what_was_typed(
    site: GitHub, talk: Conversations, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(site.host, monkeypatch)

    def visit(ui: CockpitServer) -> None:
        with tab(ui) as web:
            web.get_by_role("button", name="Duplicate retries").first.click()
            findings = web.locator(".finding")
            expect(findings).to_have_count(3)
            findings.nth(1).get_by_label("Check case 2").uncheck()
            findings.nth(2).get_by_label("Resolve the thread").uncheck()
            web.get_by_text("Ask for more changes").click()
            more = web.get_by_label("What should change?")
            more.fill("Cover the empty case")
            web.get_by_role("button", name="Refresh", exact=True).click()
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(more).to_have_value("Cover the empty case")
            expect(findings.nth(1).get_by_label("Check case 2")).not_to_be_checked()
            # A thread that opens meanwhile waits for its own choice.
            talk.items.append(point(4))
            web.get_by_role("button", name="Read again").click()
            expect(findings).to_have_count(4)
            expect(findings.nth(3)).to_contain_text("New since you chose")
            expect(findings.nth(3).get_by_label("Check case 4")).not_to_be_checked()
            expect(findings.nth(0).get_by_label("Check case 1")).to_be_checked()
            # The guide's own reading brings in another one.
            talk.items.append(point(5))
            web.get_by_role("button", name="Check again").click()
            expect(findings).to_have_count(5)
            expect(findings.nth(4).get_by_label("Check case 5")).not_to_be_checked()
            web.get_by_role("button", name="Address selected").click()
            panel = web.locator("#job")
            expect(panel).to_contain_text("Investigate 2 selected findings")
            expect(panel).to_contain_text("unchanged threads 1.")
            panel.get_by_role("button", name="No", exact=True).click()
            expect(panel).to_be_hidden()
            # Nothing started, so the same choices are still there.
            expect(more).to_have_value("Cover the empty case")
            expect(findings.nth(1).get_by_label("Check case 2")).not_to_be_checked()
            assert not talk.writes

            def approve(name: str, detail: str) -> None:
                web.get_by_role("button", name=name).click()
                expect(panel.locator("dl")).to_contain_text(detail)
                panel.get_by_role("button", name="Start").click()
                expect(web.locator("#toast")).to_contain_text("Finished", timeout=60_000)
                expect(panel).to_be_hidden()

            approve("Address selected", "1. reviewer: Check case 1")
            assert talk.writes == ["T1"]
            # A new delivery of the same PR. The other request was never sent.
            expect(more).to_have_value("Cover the empty case")
            approve("Start this work", "Cover the empty case")
            expect(more).to_have_value("")

    fake_writer(
        site.host.root,
        monkeypatch,
        f"echo more >> fix.py\n{SUBMIT} --fixed '1=covered' --fixed '2=covered' > ../reply"
        f" || {SUBMIT} > ../reply\n",
    )
    work_through(monkeypatch, visit)


def test_clickup_guided_connection_and_multi_status_mapping(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    responses = {
        "/api/v2/team": {"teams": [{"id": "007", "name": "Team"}]},
        "/api/v2/team/007/space": {"spaces": [{"id": "8", "name": "Product"}]},
        "/api/v2/space/8/list": {"lists": [{"id": "09", "name": "Checkout"}]},
        "/api/v2/space/8/folder": {"folders": []},
        "/api/v2/list/09": {
            "id": "09",
            "statuses": [{"status": s} for s in ("Building", "Coding", "Review, internal")],
        },
    }
    key = "pk_dummy_setup"

    def read(client: HTTPClient, path: str) -> dict[str, Any]:
        assert client._client.headers["Authorization"] == key
        return responses[path]

    monkeypatch.setattr(HTTPClient, "get", read)
    requests: list[Any] = []
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, requests=requests) as web,
    ):
        web.get_by_role("button", name="Set up a repository").click()
        web.get_by_role("button", name="Task tracker").click()
        web.get_by_label("Provider").select_option("clickup")
        expect(web.get_by_label("List ID")).to_have_count(0)
        token = web.get_by_label("ClickUp API token")
        expect(token).to_have_attribute("type", "password")
        token.fill(key)
        web.get_by_role("button", name="Connect ClickUp").click()
        web.get_by_role("combobox", name="Workspace", exact=True).select_option("007")
        web.get_by_label("Space", exact=True).select_option("8")
        web.get_by_label("List", exact=True).select_option("09")
        web.get_by_role("button", name="Configure statuses").click()
        web.get_by_role("button", name="Load statuses").click()
        web.get_by_label("In progress destination").select_option("Building")
        aliases = web.get_by_label("In progress aliases")
        aliases.select_option("Coding")
        aliases.select_option("Review, internal")
        expect(aliases.locator("option[value=Coding]")).to_be_disabled()
        web.get_by_role("button", name="Remove Coding from In progress").click()
        aliases.select_option(label="Other status…")
        aliases.fill("Pairing")
        aliases.press("Enter")
        web.get_by_role("button", name="Review changes").click()
        diff = web.locator(".settings-diff")
        for name in ("Building", "Review, internal", "Pairing"):
            expect(diff).to_contain_text(name)
        expect(diff).not_to_contain_text("Coding")
        expect(diff).not_to_contain_text(key)
        for req in requests:
            if key in (req.post_data or ""):
                assert (
                    req.url.endswith("/api/settings") and req.post_data_json["action"] == "clickup"
                )
        assert key not in web.evaluate("JSON.stringify([localStorage, sessionStorage])")

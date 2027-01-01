"""What the page says about work in progress, and where it leaves the reader."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Request, Route, expect

from tests.integration import (
    test_daily,
    test_delivery_status,
    test_pr_coordination,
    test_work_page,
)
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git, github, pull
from tests.integration.test_delivery import Host
from tests.integration.test_jobs import Page as Api
from tests.integration.test_jobs import reload, until
from tests.integration.test_plan_publication import tracker
from tests.integration.test_pr_coordination import GitHub
from tests.integration.test_reading import Checks
from wade.models.job import Job
from wade.services import cockpit, cockpit_reviews, jobs
from wade.services.cockpit_server import CockpitServer

site = test_pr_coordination.site
project = test_daily.project


def scrolled(web: Page) -> int:
    return round(web.evaluate("scrollY"))


def test_review_groups_use_membership_and_the_last_review(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    team = {"requestedReviewer": {"id": "team-7"}}
    direct = {"requestedReviewer": {"login": "dev"}}
    prior = {
        **test_daily.review(109, submitted=datetime.now(UTC), mine=True),
        "commit": {"oid": "f" * 40},
    }
    peer = {"viewerDidAuthor": False, "reviews": {"nodes": [prior]}}
    mock = github(
        monkeypatch,
        [
            pull(107, title="Direct", **peer, reviewRequests={"nodes": [team, direct]}),
            pull(108, title="Team request", **peer, reviewRequests={"nodes": [team]}),
            pull(109, title="New commits", **peer),
        ],
    )
    main = mock.return_value
    membership = {
        "login": "Acme",
        "teams": {"nodes": [{"id": "team-7"}], "pageInfo": {"hasNextPage": False}},
    }

    def answer(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "login=dev" not in cmd:
            return main
        return subprocess.CompletedProcess(
            cmd, 0, json.dumps({"data": {"viewer": {"login": "dev"}, "organization": membership}})
        )

    mock.side_effect = answer
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        queue = web.locator(".queue")
        for text in ("For me", "My teams", "Follow-ups"):
            expect(queue).to_contain_text(text)
        expect(queue.get_by_role("link", name="Review", exact=True)).to_have_count(3)
        expect(queue.get_by_role("button", name="Preview in Magoo")).to_have_count(1)
        membership["login"] = "different"
        web.get_by_role("button", name="Refresh", exact=True).click()
        expect(queue).not_to_contain_text("My teams")
        expect(queue).to_contain_text("For me")


def test_review_preview_and_pending_metadata_are_explicit_reads(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    monkeypatch.setattr("wade.services.approval.can_confirm", lambda: True)
    peer = pull(
        108,
        headRefName="peer",
        baseRefOid="a" * 40,
        headRepository={"nameWithOwner": "peer/client"},
        viewerDidAuthor=False,
        reviewRequests={"nodes": [{"requestedReviewer": {"login": "dev"}}]},
    )
    github(monkeypatch, [peer])
    previews = []

    def preview(root: Path, pr: Any) -> str:
        previews.append((root, pr.key.number))
        return "Magoo standard · no posting"

    monkeypatch.setattr(cockpit_reviews.magoo, "preview_request", preview)
    monkeypatch.setattr(
        cockpit_reviews, "_pending", lambda root, name, status, label: label + " #2"
    )
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        button = web.get_by_role("button", name="Preview in Magoo")
        expect(button).to_be_visible()
        assert previews == []
        with web.expect_response("**/api/reviews") as result:
            button.click()
        assert result.value.ok, result.value.text()
        expect(web.get_by_role("button", name="Copy Magoo command")).to_be_visible()
        assert previews == [(project, 108)]
        web.get_by_text("Local reviews", exact=True).click()
        web.get_by_role("button", name="Check client", exact=True).click()
        expect(web.locator(".rail")).to_contain_text("Comitia waiting for you #2")


def test_a_ready_pr_leads_and_its_page_follows_github(
    site: GitHub, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_work_page.live_view(site, monkeypatch)
    test_pr_coordination.deliver(site, monkeypatch)
    site.codex(site.head)
    with (
        CockpitServer("client", offline=False, quota=None) as ui,
        browser(ui),
        tab(ui) as web,
    ):
        first = web.locator(".work.next")
        expect(first).to_contain_text("PR #107 is ready to merge")
        first.click()
        merge = web.get_by_role("button", name="Merge", exact=True)
        expect(merge).to_be_visible()
        lead = web.locator(".lead-panel")
        expect(lead).to_contain_text("Ready to merge into")
        expect(web.locator("#view")).to_contain_text("CI passed")

        # Another tab loses its reading. This one keeps its own.
        with monkeypatch.context() as broken:
            other = web.context.new_page()
            other.goto(ui.url)
            expect(other.locator(".work.next")).to_be_visible()
            broken.setattr(cockpit, "overview", lambda *_, **__: (_ for _ in ()).throw(ValueError))
            other.locator("#refresh").click()
            expect(other.locator("#notice")).to_contain_text("Refresh failed")
        web.bring_to_front()
        site.ci = "FAILURE"
        Checks(monkeypatch).failed = {site.head: ["tests"]}
        web.get_by_role("button", name="Check again").click()
        expect(merge).to_be_hidden()
        expect(lead.locator("h2")).to_have_text("CI failed")
        expect(lead.get_by_role("button", name="Fix CI")).to_be_visible()
        expect(web.locator(".failed-check")).to_contain_text("test_retry.py")
        expect(lead).not_to_contain_text("Ready to merge")
        # Only a new reading can rank the work again.
        with web.expect_response("**/api/today"):
            web.go_back()
        expect(first).to_contain_text("Checks failed on PR #107")
        first.click()
        expect(web.locator("#view")).to_contain_text("CI failed")
        asked: list[Request] = []
        web.on("request", lambda sent: asked.append(sent) if "today" in sent.url else None)
        web.go_back()
        expect(first).to_be_visible()
        web.wait_for_timeout(500)
        assert not asked  # Nothing changed this time.


def test_today_follows_the_work_by_itself(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    cli("repo", "add", "--as", "client")
    (project / "notes.txt").write_text("Loose edits")
    bump = pull(
        7,
        title="Bump the actions",
        headRefName="bump",
        headRefOid="b" * 40,
        viewerDidAuthor=False,
        author={"login": "update-bot"},
    )
    long = "Keep one retry per checkout " * 5
    done = pull(6, title=long, headRefName="done", headRefOid="c" * 40, state="MERGED")
    done["mergedAt"] = done["createdAt"]
    done["changes"] = bump["changes"] = {"nodes": []}
    github(monkeypatch, [bump, done])
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        rows = web.locator(".list .work")
        # Edits without a task are listed. They are not what to do next.
        expect(rows.filter(has_text="Uncommitted changes without a task")).to_be_visible()
        expect(web.locator(".work.next")).to_have_count(0)
        expect(rows.filter(has_text="Bump the actions")).to_contain_text("by update-bot")

        # The page of a PR without a checkout here has its details in the main column.
        rows.filter(has_text="Keep one retry").click()
        expect(web.locator(".layout")).to_have_count(0)
        expect(web.locator("#view")).to_contain_text("#6 on GitHub")
        back, title = web.locator("#back").bounding_box(), web.locator("#title").bounding_box()
        assert back and title and back["height"] < 30 and back["y"] < title["y"]
        web.go_back()

        github(monkeypatch, [pull(8, title="Opened meanwhile", headRefOid="d" * 40), bump])
        web.evaluate("dispatchEvent(new Event('focus'))")
        web.wait_for_timeout(300)
        expect(rows.filter(has_text="Opened meanwhile")).to_have_count(0)  # Read a moment ago.
        web.clock.install()
        web.clock.fast_forward(6 * 60_000)
        web.evaluate("dispatchEvent(new Event('focus'))")
        expect(web.locator(".work", has_text="Opened meanwhile")).to_be_visible()

        # Its own reading never replaces a page that someone opened meanwhile.
        held: list[Route] = []
        web.route("**/api/today", held.append)
        web.clock.fast_forward(6 * 60_000)
        web.evaluate("dispatchEvent(new Event('focus'))")
        expect(web.locator("#fresh")).to_have_text("Updating…")
        rows.filter(has_text="Bump the actions").click()
        web.locator(".work-page").evaluate("node => { node.dataset.kept = ''; }")
        held.pop().continue_()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(web.locator("[data-kept]")).to_be_visible()


def test_going_back_returns_to_the_same_row(host: Host, page: Api, tab: Any) -> None:
    for number in range(16):
        tracker(host).create_task(f"Task {number}", "One more.", [])
    with tab(page.server) as web:
        web.set_viewport_size({"width": 1200, "height": 520})
        web.get_by_role("button", name="Tasks", exact=True).click()
        # Today can list as many rows. Wait for the page that was asked for.
        expect(web.locator("#title")).to_have_text("Tasks")
        rows = web.locator(".list .work")
        expect(rows).to_have_count(18)
        for leave in (web.go_back, web.locator("#back").click):
            rows.nth(12).scroll_into_view_if_needed()
            web.wait_for_timeout(100)
            place = scrolled(web)
            assert place > 200
            rows.nth(12).click()
            expect(web.get_by_role("button", name="Start task")).to_be_visible()
            assert scrolled(web) == 0
            held: list[Route] = []
            web.route("**/api/tasks", held.append)
            leave()
            expect(rows.nth(12)).to_be_focused()
            assert scrolled(web) == place
            # The tracker answers with the same tasks. The row stays under the pointer.
            row = rows.nth(12).element_handle()
            with web.expect_response("**/api/tasks"):
                held.pop().continue_()
            web.unroute("**/api/tasks")
            web.wait_for_timeout(100)
            assert row.evaluate("node => node === document.activeElement")
        # A new visit starts at the top.
        web.get_by_role("button", name="Today", exact=True).click()
        expect(web.locator("#title")).to_be_focused()
        assert scrolled(web) == 0

        # Fresh data keeps the place and the row someone is on.
        rows.nth(12).focus()
        web.wait_for_timeout(100)
        place = scrolled(web)
        assert place > 200
        web.evaluate("document.querySelector('#refresh').click()")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(rows.nth(12)).to_be_focused()
        assert scrolled(web) == place

        # New data can come with a new exclusion, so no earlier title shows in the meantime.
        waiting: list[Route] = []
        web.route("**/api/tasks", waiting.append)
        web.get_by_role("button", name="Tasks", exact=True).click()
        expect(web.get_by_text("Reading tasks…")).to_be_visible()
        expect(rows).to_have_count(0)
        waiting.pop().continue_()
        web.unroute("**/api/tasks")
        expect(rows).to_have_count(18)
        web.get_by_role("button", name="Today", exact=True).click()

        tracker(host).create_task("Added meanwhile", "One more.", [])
        web.get_by_role("button", name="Tasks", exact=True).click()
        expect(rows).to_have_count(19)
        web.get_by_label("Open by ID").fill("#42")
        web.get_by_role("button", name="Open", exact=True).click()
        expect(web.locator("#title")).to_have_text("Duplicate retries")


def test_running_and_finished_work_is_marked_everywhere(
    host: Host, start: Callable[..., Job], tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.github_view(host, monkeypatch)
    view = cockpit.overview("client", offline=False, quota=None)
    [key] = [c.key for c in view.cards if c.work.task and c.work.task.key.task_id == "42"]
    busy = start("stubborn", work=key)
    until(lambda: reload(busy).terminal)
    with (
        CockpitServer("client", offline=False, quota=None) as ui,
        browser(ui),
        tab(ui) as web,
    ):
        ui.launches = True
        # Up next is something else to do.
        row = web.locator(".list .work").first
        expect(web.locator(".group").first).to_contain_text("WADE is working")
        expect(row).to_contain_text("Start task · Working")
        # Every place that shows a session also says whose it is.
        whose = re.compile("^Claude Code$")
        expect(row.locator(".meta .by-tool")).to_have_text(whose)
        expect(row.locator(".by-tool > [data-tool=claude]")).to_have_count(1)
        expect(web.locator("#running .reason .by-tool")).to_have_text(whose)
        web.get_by_role("button", name="Watch").click()
        expect(web.locator("#job")).to_be_visible()
        expect(web.locator("#job-head .by-tool")).to_have_text(whose)
        web.get_by_role("button", name="Hide panel").click()
        expect(web.locator(".work.next")).not_to_contain_text("Duplicate retries")
        web.get_by_role("button", name="Tasks", exact=True).click()
        listed = web.locator(".list .work", has_text="Duplicate retries")
        expect(listed).to_contain_text("Working")
        expect(listed.locator(".by-tool")).to_have_text(whose)
        listed.click()
        expect(web.locator("#view .panel .by-tool")).to_have_text(whose)
        expect(web.get_by_role("button", name="Open", exact=True)).to_be_visible()
        for offer in ("Start task", "Plan first"):
            expect(web.locator("#view").get_by_role("button", name=offer)).to_have_count(0)

        web.get_by_role("button", name="Usage", exact=True).click()
        # Closing the panel while the result is on its way must not swallow it.
        web.locator("#running .running").click()
        expect(web.locator("#job")).to_be_visible()
        held: list[Route] = []
        web.route("**/api/jobs", held.append)
        while not held:
            web.wait_for_timeout(50)
        jobs.request(reload(busy), "stop")
        until(lambda: not jobs.live(reload(busy)))
        web.get_by_role("button", name="Hide panel").click()
        held.pop(0).continue_()
        web.unroute("**/api/jobs")
        ended = web.locator("#running .ended")
        expect(ended).to_contain_text("Stopped")
        expect(web).to_have_title("(1) Usage · WADE")
        ended.locator(".running").click()
        expect(web.locator("#job-head")).to_contain_text("Stopped")
        web.get_by_role("button", name="Hide panel").click()
        expect(web.locator("#running")).to_be_hidden()
        expect(web).to_have_title("Usage · WADE")
        web.get_by_role("button", name="Today", exact=True).click()
        expect(web.locator(".work", has_text="Duplicate retries")).to_contain_text("Open task")


def test_the_count_leaves_out_idle_checkouts(project: Path, tab: Any) -> None:
    cli("repo", "add", "--as", "client")
    for name in ("first", "second"):
        git("worktree", "add", "-q", "-b", name, str(project.parent / name))
    (project / "change.py").write_text("work\n")
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator(".quiet summary")).to_have_text("2 other checkouts")
        expect(web.locator(".group")).to_have_text("In progress1")
        # Standup explains Today, so it opens from there and leads back.
        places = web.get_by_role("navigation", name="Workspace").get_by_role("button")
        expect(places).to_have_text(["Today", "Tasks", "Plans", "Usage", "Settings"])
        web.get_by_role("button", name="View standup").click()
        expect(web.get_by_role("heading", level=1)).to_have_text("Standup")
        expect(places.first).to_have_attribute("aria-current", "true")
        web.locator("#back").click()
        web.locator(".quiet summary").click()
        row = web.locator(".quiet .work").nth(1)
        row.click()
        expect(web.locator("#back")).to_be_visible()
        web.go_back()
        expect(row).to_be_visible()
        expect(row).to_be_focused()
        # An idle checkout stays folded, and is still easy to find by its branch.
        web.keyboard.press("/")
        web.keyboard.type("second")
        expect(web.get_by_role("group", name="Your work").get_by_role("option")).to_have_count(1)
        web.keyboard.press("Enter")
        expect(web.get_by_role("heading", level=1)).to_have_text("second")

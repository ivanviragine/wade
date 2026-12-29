"""Choose what every page shows, and group repositories into projects."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from playwright.sync_api import Page, Request, Route, expect

from tests.browser.test_briefing import show
from tests.integration import test_ask_chat, test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git, pull
from wade.models.ask import AskChoice
from wade.models.cockpit_ask import AskOperation, AskRequest
from wade.models.cockpit_launch import Ready
from wade.models.cockpit_settings import ApplySettings, SetupOperation
from wade.models.job import Job, Question
from wade.services import briefing, cockpit_ask, jobs, personal, repo_groups, visits
from wade.services.cockpit_server import CockpitServer
from wade.utils.http import HTTPClient

project = test_daily.project
TITLES = {
    "api": "Retry failed payments",
    "web": "Show the fee",
    "shared": "New amount field",
    "blog": "Fix a typo",
}


@pytest.fixture
def repos(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Four repositories, each with one pull request that waits for its developer."""
    git("remote", "add", "origin", test_daily.ORIGIN)
    pages = {}
    for number, (name, title) in enumerate(TITLES.items(), start=17):
        root = project.parent / name
        git("clone", "-q", str(project), str(root))
        git("-C", str(root), "remote", "set-url", "origin", f"https://github.com/acme/{name}")
        cli("repo", "add", str(root), "--as", name)
        failed = {"oid": git("rev-parse", "HEAD"), "statusCheckRollup": {"state": "FAILURE"}}
        asked: dict[str, Any] = {"reviewDecision": "CHANGES_REQUESTED"}
        waits = {"commits": {"nodes": [{"commit": failed}]}} if number % 2 else asked
        row = pull(
            number,
            title=title,
            **waits,
            headRefName=f"topic-{number}",
            headRepository={"nameWithOwner": f"acme/{name}"},
            url=f"https://github.com/acme/{name}/pull/{number}",
            createdAt=datetime.now(UTC).isoformat(),
            changes={"nodes": []},
        )
        found = {
            "nameWithOwner": f"acme/{name}",
            "defaultBranchRef": {"name": "main"},
            **test_daily.listed([row]),
            "issues": {"nodes": []},
        }
        pages[name] = json.dumps({"data": {"viewer": {"login": "dev"}, "repository": found}})

    def answer(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        name = next(arg[5:] for arg in cmd if arg.startswith("name="))
        return subprocess.CompletedProcess(cmd, 0, pages[name])

    monkeypatch.setattr("wade.providers.daily.run", answer)


def quiet(web: Page) -> None:
    """These repositories have no tracker to answer. Find works without one."""

    def answer(route: Route) -> None:
        name = json.loads(route.request.post_data or "{}").get("project")
        page = {"project": name, "tracker": "GitHub", "tasks": [], "more": False}
        route.fulfill(json={**page, "task": {"work": ""}, "body": ""})

    web.route("**/api/tasks", answer)
    read = {"files": [], "checks": [], "installed": [], "chosen": None}
    web.route("**/api/read", lambda route: route.fulfill(json=read))


def test_a_retired_view_can_be_replaced_without_showing_other_work(repos: None, tab: Any) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        expect(web.locator("#fresh")).to_contain_text("Updated")
        web.evaluate(
            """() => sessionStorage.setItem("wade-view", JSON.stringify({kind:"retired"}))"""
        )
        web.reload()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        view = web.locator("#view")
        expect(view).to_contain_text("no longer exists")
        expect(view).not_to_contain_text(TITLES["blog"])
        view.get_by_role("button", name="Show all repositories").click()
        expect(view.locator(".queue")).to_contain_text(TITLES["blog"])


def test_a_project_narrows_every_page_and_never_hides_that_work_waits(
    repos: None, tab: Any
) -> None:
    cli("project", "create", "Payments", "api", "web", "shared")
    cli("project", "create", "Mobile app", "shared")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        switch = web.get_by_role("button", name="Change what WADE shows")
        expect(switch).to_contain_text("All repositories")
        expect(view.locator(".queue")).to_contain_text(TITLES["blog"])
        switch.click()
        menu = web.get_by_role("dialog", name="What to show")
        projects = menu.get_by_role("group", name="Projects")
        expect(projects.get_by_role("option", name="Payments")).to_contain_text("3 for you")
        expect(projects.get_by_role("option", name="No project")).to_contain_text("1 for you")
        # The keyboard alone is enough.
        web.keyboard.type("mob")
        expect(menu.get_by_role("option")).to_have_count(1)
        web.keyboard.press("Enter")
        expect(menu).to_be_hidden()
        expect(switch).to_contain_text("Mobile app")
        expect(view.locator(".queue")).to_contain_text(TITLES["shared"])
        expect(view.locator(".queue")).not_to_contain_text(TITLES["api"])
        outside = view.locator(".outside")
        expect(outside).to_contain_text("3 more items for you outside this view")
        # The choice goes along to other pages and survives a reload.
        web.locator("[data-page=usage]").click()
        expect(view.get_by_role("heading", name="shared")).to_be_visible()
        expect(view.get_by_role("heading", name="blog")).to_have_count(0)
        web.reload()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(switch).to_contain_text("Mobile app")
        # Find puts it first and still reaches the rest.
        web.keyboard.press("/")
        web.keyboard.type("e")
        found = web.locator("#finder")
        expect(found.get_by_role("group", name="Your work")).to_contain_text(TITLES["shared"])
        expect(found.get_by_role("group", name="Outside Mobile app")).to_contain_text("api")
        found.get_by_role("group", name="Outside Mobile app").get_by_role(
            "option", name=TITLES["api"]
        ).click()
        expect(web.locator("#title")).to_contain_text(TITLES["api"])
        expect(web.locator("#outside")).to_contain_text("Outside Mobile app")
        web.locator("[data-page=today]").click()
        expect(web.locator("#outside")).to_be_hidden()
        outside.get_by_role("button", name="Show all").click()
        expect(view.locator(".queue")).to_contain_text(TITLES["blog"])


def running(alias: str | None, label: str, group: str = "") -> str:
    """An action that waits for an answer, as its own process would have saved it."""
    place = personal.by_alias(alias) if alias else None
    request: SetupOperation | AskOperation
    if place:
        change = ApplySettings(action="apply", project=place.alias, key="0" * 20)
        request = SetupOperation(
            root=place.root, common_dir=place.common_dir, alias=place.alias, request=change
        )
    else:
        asked = AskRequest(action="ask", choice=AskChoice(tool=AIToolID.CODEX), group=group)
        ready = cockpit_ask.respond(None, asked.model_dump_json().encode(), offline=False)
        assert isinstance(ready, Ready) and isinstance(ready.request, AskOperation)
        request = ready.request
    job = Job(
        project=alias or "Payments",
        label="Save settings",
        subject=label,
        common=place.common_dir if place else Path.home(),
        request=request,
        question=Question(kind="confirm", text="Save this?"),
    )
    jobs.save(job)
    return job.id


def slow(web: Page, *routes: str) -> None:
    """Delay these answers inside the page. A pause in the test would delay its clicks as well."""
    web.evaluate(
        """routes => {
          const real = window.fetch;
          window.fetch = async (path, ...more) => {
            if (routes.some(name => path.endsWith("/api/" + name)))
              await new Promise(go => setTimeout(go, 400));
            return real(path, ...more);
          };
        }""",
        routes,
    )


def test_nothing_of_another_repository_shows_on_any_page(
    repos: None, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every page at once, so that a new one cannot forget what the header says."""
    monkeypatch.setattr(jobs, "_STARTING", timedelta(hours=1))
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    cli("project", "create", "Payments", "api", "web")
    ended = datetime.now(UTC) - timedelta(minutes=50)
    for name in TITLES:
        running(name, f"Action in {name}")
        job = jobs.load(personal.by_alias(name).common_dir, running(name, f"Ended in {name}"))
        jobs.save(job.model_copy(update={"state": "failed", "question": None, "updated": ended}))
    running(None, "Question about Payments", repo_groups.bound("Payments"))
    visits.Log(None).look(datetime.now(UTC) - timedelta(hours=2))

    def tasks(route: Route) -> None:
        asked = json.loads(route.request.post_data or "{}")
        name = asked["project"]
        row = {"id": "7", "label": "#7", "title": f"Task in {name}", "state": "open"}
        more = {"labels": [f"label-{name}"], "updated": None, "work": f"task-{name}"}
        page = {"project": name, "tracker": "GitHub"}
        if asked["action"] == "list":
            route.fulfill(json={**page, "tasks": [{**row, **more}], "more": False})
        else:
            about = {"url": None, "body": "", "depends_on": [], "target": None}
            route.fulfill(json={**page, "task": {**row, **more}, **about})

    plans = [
        {
            "project": name,
            "id": "p" + name,
            "title": f"Plan in {name}",
            "updated": datetime.now(UTC).isoformat(),
            "state": "ready",
            "tasks": 0,
        }
        for name in TITLES
    ]

    def planning(route: Route) -> None:
        if json.loads(route.request.post_data or "{}").get("action") != "list":
            return route.fallback()
        marks = {alias: repo_groups.mark([personal.by_alias(alias)]) for alias in TITLES}
        return route.fulfill(json={"plans": plans, "projects": list(TITLES), "marks": marks})

    # What a form offers under "Outside Payments" is a choice, and says what it is.
    leaks = """names => {
      const page = document.body.cloneNode(true);
      const apart = "script, template, dialog, optgroup[label^=Outside], #scope-menu";
      for (const node of page.querySelectorAll(apart)) node.remove();
      const texts = [], walk = document.createTreeWalker(page, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) texts.push(walk.currentNode.data);
      for (const node of page.querySelectorAll("[title], [aria-label]"))
        texts.push(node.title, node.ariaLabel);
      const said = texts.join(" ").replace("Use a shared integration branch", "");
      const all = " " + said.replace(/[^a-z]+/gi, " ") + " ";
      return names.filter(name => all.includes(" " + name + " "));
    }"""
    others = ["shared", "blog", TITLES["shared"], TITLES["blog"]]
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        web.route("**/api/tasks", tasks)
        web.route("**/api/plans", planning)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        strip = web.locator("#running")
        expect(strip).to_contain_text("Action in blog")
        assert set(web.evaluate(leaks, others)) == set(others)  # It does find them.
        slow(web, "standup", "report", "ask")
        show(web, "Payments")
        shown = {
            "today": TITLES["web"],
            "standup": "Your update",
            "sources": "web · local",
            "tasks": "Task in web",
            "new-task": "Create task",
            "plans": "Plan in web",
            "new-plan": "Choose where to plan",
            "usage": "Delivery history",
            "settings": "Primary checkout",
            "ask": "Start terminal",
            "check": "What should WADE look at?",
            "calendar": "Connect Google Calendar",
        }
        for page, text in shown.items():
            web.evaluate("page => { location.hash = '/' + page; }", page)
            expect(view).to_contain_text(text)
            # A report arrives after the page that asked for it.
            expect(view).not_to_contain_text(re.compile("(Reading|Checking) (your|the|this)"))
            expect(view).not_to_contain_text(re.compile("Reading (standup|delivery|local)"))
            web.wait_for_timeout(250)
            assert web.evaluate(leaks, others) == [], page
            # The questions of other work count, without a word about them.
            expect(strip).to_contain_text("Action in web")
            expect(strip).to_contain_text("Question about Payments")
            expect(strip).to_contain_text("2 questions for you outside Payments")
        assert web.title().startswith("(3)")
        web.evaluate("location.hash = '/ask'")
        about = view.get_by_label("Repositories")
        assert about.evaluate("node => node.selectedOptions[0].text") == "Payments"
        # The page of one repository follows as well, unless someone chose another one there.
        web.evaluate("location.hash = '/settings'")
        picker = view.get_by_label("Repository checkout")
        expect(picker).to_have_value("api")
        show(web, "blog")
        expect(picker).to_have_value("blog")
        picker.select_option("web")
        expect(view).to_contain_text("/web")
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(picker).to_have_value("web")
        # A narrower view leaves out a conversation that also reads something else.
        expect(strip).not_to_contain_text("Question about Payments")
        web.evaluate("location.hash = '/'")
        summary = view.get_by_role("region", name="Since you left")
        expect(summary).to_contain_text("Ended in blog")
        expect(summary).not_to_contain_text("Ended in web")
        strip.get_by_role("button", name="Show all").click()
        expect(web.locator("#scope")).to_contain_text("All repositories")
        for name in TITLES:
            expect(strip).to_contain_text(f"Action in {name}")
        expect(summary).to_contain_text("Ended in web")


def test_shared_work_keeps_the_action_of_another_repository_to_itself(
    repos: None, project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "_STARTING", timedelta(hours=1))
    twin = project.parent / "twin"
    git("clone", "-q", str(project), str(twin))
    git("-C", str(twin), "remote", "set-url", "origin", "https://github.com/acme/api")
    cli("repo", "add", str(twin), "--as", "twin")
    running("api", "Secret question")
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,  # A reading that fails on purpose.
    ):
        quiet(web)
        work: list[str] = []

        def attach(route: Route) -> None:
            answer = route.fetch()
            body = answer.json()
            for job in body["jobs"]:
                job["work"] = work[0] if work else ""
            route.fulfill(response=answer, json=body)

        web.route("**/api/jobs", attach)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        assert ui.view
        [card] = [c for c in ui.view.cards if c.work.pulls and c.work.pulls[0].key.number == 17]
        assert card.work.places == ("api", "twin")
        work.append(card.key)
        row = view.locator(".queue .row").filter(has_text=TITLES["api"])
        expect(row.get_by_role("button", name="Answer")).to_be_visible()
        show(web, "twin")
        expect(row).to_contain_text("WADE works on it outside twin")
        expect(row.get_by_role("button", name="Show all repositories")).to_be_visible()
        row.locator(".work").click()
        expect(view).to_contain_text("WADE is working on it")
        expect(view).not_to_contain_text("Save settings")
        # Its page follows the header while it is open.
        show(web, "api")
        expect(view).to_contain_text("WADE needs your answer")
        show(web, "twin")
        expect(view).not_to_contain_text("WADE needs your answer")
        # Nobody knows what belongs to this view after a reading that failed.
        strip = web.locator("#running")
        expect(strip).to_contain_text("1 question for you outside twin")
        web.route("**/api/jobs", lambda route: None)  # The strip does not wait for the next one.
        web.route("**/api/today", lambda route: route.fulfill(status=400, json={}))
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#notice")).to_contain_text("Refresh failed")
        expect(strip).to_contain_text("1 question for you")
        expect(strip).not_to_contain_text("Secret question")


def test_a_shared_task_leaves_the_work_of_another_repository_there(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two repositories list the task. The checkout and its details belong to one of them."""
    git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    cli("link", "PAY-142")
    second = project.parent / "second"
    git("clone", "-q", str(project), str(second))
    git("-C", str(second), "remote", "set-url", "origin", "https://github.com/acme/two")
    tracker = ("--provider", "clickup", "--team-id", "workspace", "--list-id", "list")
    cli("repo", "add", str(second), "--as", "second", *tracker, "--token-env", "CLIENT_CLICKUP")
    test_daily.github(monkeypatch, [])
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        assert ui.view
        [work] = [card.work for card in ui.view.cards if card.work.task]
        assert work.local and work.holders == ("client",)
        show(web, "second")
        row = view.locator(".queue .work").filter(has_text="Retry checkout")
        expect(row).to_contain_text("In progress outside second")
        row.click()
        expect(view).to_contain_text("Another repository already works on this task.")
        folder = str(project)
        expect(view).not_to_contain_text(folder)
        view.get_by_role("button", name="Show all repositories").click()
        expect(view).to_contain_text(folder)


def test_a_task_with_a_pull_request_in_two_repositories_shows_each_view_its_own(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One task, two repositories that work on it and a third one that only lists it."""
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    ask = Mock(return_value=test_ask_chat.reply(answer="Nothing yet."))
    monkeypatch.setattr(api, "ask", ask)
    git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    pages = {}
    tracker = ("--provider", "clickup", "--team-id", "workspace", "--list-id", "list")
    head = git("rev-parse", "HEAD")
    broken = {"oid": head, "statusCheckRollup": {"state": "FAILURE"}}
    for name, rows in {
        "client": [pull(107, title="Client half")],
        "second": [
            pull(
                230,
                title="Server half",
                headRefName="server-side",
                headRepository={"nameWithOwner": "acme/second"},
                url="https://github.com/acme/second/pull/230",
                changes={"nodes": []},
                commits={"nodes": [{"commit": broken}]},
            )
        ],
        "third": [],
    }.items():
        root = project.parent / name
        if name != "client":
            git("clone", "-q", str(project), str(root))
            git("-C", str(root), "remote", "set-url", "origin", f"https://github.com/acme/{name}")
            cli("repo", "add", str(root), "--as", name, *tracker, "--token-env", "CLIENT_CLICKUP")
        found = {
            "nameWithOwner": f"acme/{name}",
            "defaultBranchRef": {"name": "main"},
            **test_daily.listed(rows),
            "issues": {"nodes": []},
        }
        pages[name] = json.dumps({"data": {"viewer": {"login": "dev"}, "repository": found}})

    def answer(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        name = next(arg[5:] for arg in cmd if arg.startswith("name="))
        return subprocess.CompletedProcess(cmd, 0, pages[name])

    monkeypatch.setattr("wade.providers.daily.run", answer)
    cli("link", "PAY-142")
    second = project.parent / "second"
    git("-C", str(second), "checkout", "-q", "-b", "server-side")
    monkeypatch.chdir(second)
    cli("link", "PAY-142")
    monkeypatch.chdir(project)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        ui.attended = True
        reads: set[tuple[str, str, str]] = set()

        def read(route: Route) -> None:
            wanted = json.loads(route.request.post_data or "{}")
            action, name = wanted["action"], wanted.get("project", "")
            reads.add((web.locator("#scope").inner_text().strip(), action, name))
            tasks = {"project": name, "tracker": "ClickUp", "tasks": [], "more": False}
            text = {"task": {"work": card.key}, "body": f"Read in {name}"}
            route.fulfill(json={"checks": [], "installed": [], "chosen": None, **tasks, **text})

        web.route("**/api/read", read)
        web.route("**/api/tasks", read)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        assert ui.view
        [card] = [card for card in ui.view.cards if card.work.task]
        assert card.work.holders == ("client", "second") and set(card.shares) == {
            "client",
            "second",
        }
        assert card.shares["second"].rank < card.shares["client"].rank
        row = view.locator(".queue").get_by_text("Retry checkout").locator("xpath=ancestor::button")
        folders = {"client": str(project), "second": str(second)}
        for name, here, there in (("client", "107", "230"), ("second", "230", "107")):
            show(web, name)
            web.evaluate("location.hash = '/'")
            expect(row).to_contain_text("#" + here)
            expect(view).not_to_contain_text("#" + there)
            expect(view.locator(".queue")).to_contain_text(
                "Checks failed on PR #230" if name == "second" else "1 more item for you outside"
            )
            row.click()
            expect(view).to_contain_text(folders[name])
            expect(view).to_contain_text("Another repository also has a part of this work.")
            expect(view).to_contain_text(f"Read in {name}")
            # A displayed commit hash can contain the other PR's digits.
            expect(view).to_contain_text("#" + here)
            expect(view).not_to_contain_text("#" + there)
            expect(view).not_to_contain_text(folders["client" if name == "second" else "second"])
            # Find keeps the other one apart, under its own repository.
            web.get_by_role("button", name="Find").click()
            web.locator("#find-text").fill(there)
            found_ = web.locator("#find-list")
            expect(found_).to_contain_text("Outside " + name)
            expect(found_).not_to_contain_text("Your work")
            # Its page needs the whole work to show that part.
            found_.get_by_role("option").filter(has_text="#" + there).click()
            expect(web.locator("#scope")).to_contain_text("All repositories")
            expect(view).to_contain_text("#" + there)
        show(web, "third")
        web.evaluate("location.hash = '/'")
        expect(row).to_contain_text("In progress outside third")
        expect(view.locator(".queue")).to_contain_text("1 more item for you outside")
        for text in ("#107", "#230"):
            expect(view.locator(".queue")).not_to_contain_text(text)
        row.click()
        expect(view).to_contain_text("Another repository already works on this task.")
        expect(view).to_contain_text("Read in third")
        assert {row for row in reads if row[1] == "checks"} == {("second", "checks", "second")}
        # The assistant hears about the task, and nothing about a PR that this view leaves out.
        web.keyboard.press("Control+k")
        web.get_by_label("Message WADE").fill("What is next?")
        web.get_by_label("Message WADE").press("Enter")
        expect(web.locator("#chat")).to_contain_text("Nothing yet.")
        sent = ask.call_args.args[0].prompt
        facts = json.loads(sent.rsplit("\n", 1)[-1])
        assert facts["projects"] == ["third"]
        assert facts["page"]["task"] == "86Ab" and facts["page"]["pr"] is None
        # Coverage timestamps can contain either PR number in the fractional seconds.
        for observation in facts["today"]["coverage"]:
            observation.pop("at", None)
        scoped = json.dumps(facts)
        assert "PAY-142" in scoped
        for hidden in ("Client half", "Server half", "107", "230"):
            assert hidden not in scoped
        web.keyboard.press("Escape")
        web.evaluate("location.hash = '/'")
        show(web, "All repositories")
        expect(row).to_contain_text("#107")
        expect(row).to_contain_text("#230")


def test_a_clone_without_the_tracker_shows_the_pull_request_alone(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two clones have the PR. Only one of them reads the tracker that has its task."""
    git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    twin = project.parent / "twin"
    git("clone", "-q", str(project), str(twin))
    git("-C", str(twin), "remote", "set-url", "origin", test_daily.ORIGIN)
    cli("repo", "add", str(twin), "--as", "twin")
    # Someone else said something about it during an absence.
    test_daily.github(monkeypatch, [pull(107, title="Client half")])
    cli("link", "PAY-142")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        assert ui.view
        [card] = [card for card in ui.view.cards if card.work.pulls]
        assert card.work.task and card.work.holders == ("client", "twin")
        assert card.shares["twin"].subject == "PR #107 · Client half"
        assert card.work.readers == ("client",) and "client" not in card.shares
        for places, title in ((("client",), "Retry checkout"), (("client", "twin"), "Client half")):
            assert briefing.name_of(card.work, card.subject, places) == title
        show(web, "client")
        expect(view.locator(".queue")).to_contain_text("Retry checkout")
        show(web, "twin")
        row = view.locator(".queue .work").filter(has_text="Client half")
        expect(row).to_contain_text("#107")
        row.click()
        expect(web.locator("#title")).to_have_text("Client half")
        for text in ("Retry checkout", "PAY-142", "Open task", str(project)):
            expect(web.locator("main")).not_to_contain_text(text)
        # Its own tracker is asked about a task with this ID, and has not answered yet.
        web.route("**/api/tasks", lambda route: None)
        web.evaluate("id => { location.hash = '/task/twin/' + id; }", card.work.task.key.task_id)
        expect(web.locator("#title")).to_have_text("Task")


def test_the_most_urgent_part_of_shared_work_speaks_for_a_view(repos: None, tab: Any) -> None:
    """One task with a PR in each of three repositories, and all of them have the same number."""
    cli("project", "create", "Payments", "api", "web")
    clicked: list[str] = []
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        # Wait for the private link to be ready for reload before replacing Today's response.
        expect(web.locator("#fresh")).to_contain_text("Updated")

        def share(name: str, kind: str, reason: str, group: str = "you") -> dict[str, Any]:
            key = {"repository": f"github.com/acme/{name}", "number": 7}
            action = {"project": name, "projects": [name], "subject": "", "kind": kind, "pr": key}
            action |= {"reason": reason, "actionable": group == "you"}
            stands = {"action": action, "group": group, "steps": [], "headline": ""}
            rank = {"checks": 0, "merge": 2}.get(kind, 6)
            return {**stands, "feedback": [f"Note of {name}"], "waiting_for": [], "rank": rank}

        def answer(route: Route) -> None:
            found = route.fetch()
            body = found.json()
            rows = {c["work"]["project"]: c for c in body["cards"] if c["work"]["pulls"]}
            if not rows:  # What this computer knows before GitHub answers.
                return route.fulfill(response=found)
            card = rows["api"]
            names = ("api", "web", "shared")
            pulls = [rows[name]["work"]["pulls"][0] for name in names]
            for pull_ in pulls:
                pull_["key"]["number"] = 7
            holds = {"lists": False, "holds": True, "commits": []}
            parts = {n: {**holds, "pulls": [p["url"]]} for n, p in zip(names, pulls, strict=True)}
            local = [
                {"project": name, "delivery": {"pr": pull["key"], "phase": "published"}}
                for name, pull in zip(names, pulls, strict=True)
            ]
            card["work"] |= {"pulls": pulls, "local": local, "also": [], "parts": parts}
            failed = "Checks failed on PR #7"
            card["shares"] = {
                "api": share("api", "waiting", "Waiting for review", "started"),
                "web": share("web", "merge", "PR #7 is ready to merge"),
                "shared": share("shared", "checks", failed),
            }
            if clicked:  # Afterwards the one in web fails as well, and the first one is ready.
                card["shares"]["web"] = share("web", "checks", failed)
                card["shares"]["api"] = share("api", "merge", "PR #7 is ready to merge")
            card["controls"] = [
                {"id": name, "project": name, "row": index, "kind": "merge", "label": "Merge"}
                for index, name in enumerate(names)
            ]
            card["group"] = "you"
            body["cards"] = [card]
            route.fulfill(response=found, json=body)

        def act(route: Route) -> None:
            clicked.append(json.loads(route.request.post_data or "{}")["id"])
            route.fulfill(json={"message": "Merging", "job": None, "command": None})

        web.route("**/api/today", answer)
        web.route("**/api/action", act)
        web.reload()
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        show(web, "Payments")
        expect(view).to_contain_text("PR #7 is ready to merge")
        expect(view).to_contain_text("1 more item for you outside this view")
        view.get_by_role("button", name="Merge", exact=True).click()
        expect(view).to_contain_text("Merging")
        assert clicked == ["web"]
        # The same words about a PR with the same number are still about another one.
        web.get_by_role("button", name="Refresh").click()
        # Both wait for the developer. The failed checks come before the merge.
        expect(view).to_contain_text("Checks failed on PR #7")
        show(web, "web")
        expect(view).to_contain_text("Checks failed on PR #7")
        expect(view).to_contain_text("1 more item for you outside this view")


def test_a_form_always_asks_for_a_repository_that_it_does_not_know(project: Path, tab: Any) -> None:
    cli("repo", "add", "--as", "client")
    cli("project", "create", "Later")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        show(web, "Later")
        for page in ("new-task", "new-plan"):
            web.evaluate("page => { location.hash = '/' + page; }", page)
            expect(view.get_by_label("Repository")).to_have_value("")


def without_standup(web: Page) -> None:
    # These tests remove repositories while a draft remains open. A stale background
    # standup should be refused, and its timing does not affect the draft assertion.
    web.route("**/api/standup", lambda route: route.fulfill(json={"days": [], "today": []}))


def test_what_someone_wrote_never_moves_to_another_repository(
    repos: None, project: Path, tab: Any
) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        without_standup(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        choices = {"task": None, "base": "main", "branches": ["main", "v2"], "tracker": "GitHub"}
        choices |= {"recipe": None, "recipes": [], "comitia": False, "drafts": False}

        def plans(route: Route) -> None:
            name = json.loads(route.request.post_data or "{}").get("project")
            route.fulfill(json={"project": name, **choices})

        web.route("**/api/plans", plans)
        place = view.get_by_label("Repository")
        # A branch belongs to one repository. The page follows the header while nobody wrote a text.
        web.evaluate("location.hash = '/new-plan'")
        show(web, "api")
        view.get_by_text("Base, recipe and approaches").click()
        view.get_by_label("Base branch").select_option("v2")
        show(web, "web")
        expect(place).to_have_value("web")
        expect(view.get_by_label("Base branch")).to_have_value("")
        show(web, "All repositories")
        place.select_option("api")
        brief = view.get_by_label("What should this accomplish?")
        brief.fill("Retry the payment once.")
        web.evaluate("location.hash = '/new-task'")
        place.select_option("api")
        view.get_by_label("Title").fill("Retry once")
        for name in ("api", "shared", "blog"):
            cli("repo", "remove", name)
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        # Only web is left, and nobody chose it for this task.
        expect(place.locator("option")).to_have_text(["Choose a repository", "web"])
        expect(place).to_have_value("")
        expect(view.get_by_label("Title")).to_have_value("Retry once")
        web.evaluate("location.hash = '/new-plan'")
        expect(place).to_have_value("")
        place.select_option("web")
        expect(brief).to_have_value("Retry the payment once.")
        # Another repository takes the name. Neither text belongs to that one.
        web.evaluate("location.hash = '/new-task'")
        place.select_option("web")
        cli("repo", "remove", "web")
        cli("repo", "add", str(project.parent / "blog"), "--as", "web")
        web.get_by_role("button", name="Refresh").click()
        expect(place).to_have_value("")
        web.evaluate("location.hash = '/new-plan'")
        expect(place).to_have_value("")


def test_pages_follow_a_project_whose_repositories_change(repos: None, tab: Any) -> None:
    cli("project", "create", "Payments", "api", "web")
    cli("project", "create", "Later")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        show(web, "Payments")
        web.evaluate("location.hash = '/standup'")
        expect(view).not_to_contain_text("Reading standup")
        web.evaluate("location.hash = '/settings'")
        picker = view.get_by_label("Repository checkout")
        expect(picker).to_have_value("api")
        web.evaluate("location.hash = '/projects'")
        card = view.get_by_role("region", name="Payments")
        card.get_by_role("button", name="Edit").click()
        form = view.locator(".project-form")
        form.get_by_role("checkbox", name="api").uncheck()
        slow(web, "projects")
        form.get_by_role("button", name="Save").click()
        # Nothing typed now could reach the answer that is on its way.
        expect(form.get_by_label("Name")).to_be_disabled()
        expect(card.locator(".tree li")).to_have_count(1)
        # A reading that began before a save must not bring back the earlier name.
        with web.expect_response("**/api/today") as reading:
            web.get_by_role("button", name="Refresh").click()
        old = reading.value.json()
        expect(web.locator("#refresh")).to_be_enabled()
        web.route("**/api/today", lambda route: route.fulfill(json=old))
        for _ in range(4):
            slow(web, "today")
        web.get_by_role("button", name="Refresh").click()
        card.get_by_role("button", name="Edit").click()
        form.get_by_label("Name").fill("Checkout")
        form.get_by_role("button", name="Save").click()
        renamed = view.get_by_role("region", name="Checkout")
        expect(renamed).to_be_visible()
        expect(web.locator("#refresh")).to_be_disabled()  # The old reading is still on its way.
        expect(web.locator("#refresh")).to_be_enabled()
        expect(renamed).to_be_visible()
        # Removing one registration keeps a tick for a repository with the same identity.
        web.unroute("**/api/today")
        renamed.get_by_role("button", name="Edit").click()
        form.get_by_label("Name").fill("Checkout 2")
        form.get_by_role("checkbox", name="blog").check()
        cli("repo", "remove", "shared")
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#refresh")).to_be_enabled()
        expect(form.get_by_role("checkbox", name="shared")).to_have_count(0)
        expect(form.get_by_role("checkbox", name="blog")).to_be_checked()
        expect(form.get_by_role("checkbox", name="web")).to_be_checked()
        expect(form.get_by_label("Name")).to_have_value("Checkout 2")
        # Someone deletes it elsewhere. What stands in the form can still make a new one.
        cli("project", "delete", "Checkout")
        web.get_by_role("button", name="Refresh").click()
        expect(form).to_contain_text("Someone deleted this project.")
        form.get_by_label("Name").fill("Payments")
        form.get_by_role("button", name="Create project").click()
        expect(card.locator(".tree li")).to_have_count(2)
        cli("project", "remove", "Payments", "blog")
        web.get_by_role("button", name="Refresh").click()
        expect(card.locator(".tree li")).to_have_count(1)
        show(web, "Payments")
        # An alias can move while a project is saved. Then its new list belongs to other work.
        web.evaluate("location.hash = '/projects'")

        def moved(route: Route) -> None:
            found = route.fetch()
            route.fulfill(response=found, json=found.json() | {"registered": "0" * 8})

        web.route("**/api/projects", moved)
        card.get_by_role("button", name="Edit").click()
        form.get_by_role("radio", name="Rose").check()
        with web.expect_request("**/api/today"):
            form.get_by_role("button", name="Save").click()
        expect(view.locator(".project.p-rose")).to_be_visible()
        web.unroute("**/api/projects")
        # An earlier report is about a repository that has left.
        with web.expect_request("**/api/standup"):
            web.evaluate("location.hash = '/standup'")
        web.evaluate("location.hash = '/settings'")
        expect(picker).to_have_value("web")
        # Someone opened blog from here. Once the header has been there, it is no choice any more.
        picker.select_option("blog")
        expect(view).to_contain_text("/blog")
        show(web, "blog")
        expect(picker).to_have_value("blog")
        show(web, "Payments")
        expect(picker).to_have_value("web")
        # An empty project opens nothing by itself, and leaves out no account.
        show(web, "Later")
        expect(view).to_contain_text("Later has no repositories yet")
        expect(picker).to_have_value("")
        picker.select_option("blog")
        expect(view).to_contain_text("/blog")
        web.evaluate("location.hash = '/usage'")
        expect(view).to_contain_text("AI limits")
        expect(view).to_contain_text("Later has no repositories yet")


def test_a_late_form_never_fills_a_choice_that_was_cleared(repos: None, tab: Any) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        quiet(web)
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        web.evaluate("location.hash = '/new-plan'")
        expect(view).to_contain_text("Choose where to plan this change.")
        slow(web, "plans")
        web.route("**/api/plans", lambda route: route.fulfill(json={}))
        place = view.get_by_label("Repository")
        with web.expect_response("**/api/plans"):
            place.select_option("api")
            place.select_option("")
        web.wait_for_timeout(250)
        expect(view).to_contain_text("Choose where to plan this change.")
        expect(view.locator("fieldset")).to_have_count(0)


def test_the_chat_says_what_it_is_about_and_follows_the_header(
    repos: None, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    ask = Mock(return_value=test_ask_chat.reply(answer="Start with the fee."))
    monkeypatch.setattr(api, "ask", ask)
    cli("project", "create", "Payments", "web")
    cli("project", "create", "Mobile app", "shared")
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=2) as web,  # A changed project and a reading that fails.
    ):
        ui.attended = True
        expect(web.locator("#fresh")).to_contain_text("Updated")
        chat = web.locator("#chat")
        entry = chat.get_by_label("Message WADE")
        about = chat.get_by_label("Chat scope")
        chosen = "node => node.selectedOptions[0].text"
        show(web, "Payments")
        web.keyboard.press("Control+k")
        entry.fill("What next?")
        assert about.evaluate(chosen) == "Payments"
        entry.press("Enter")
        expect(chat).to_contain_text("Start with the fee.")
        sent = ask.call_args.args[0].prompt
        assert TITLES["web"] in sent and TITLES["shared"] not in sent and TITLES["api"] not in sent
        web.keyboard.press("Escape")
        show(web, "Mobile app")
        web.keyboard.press("Control+k")
        # The conversation stays until its developer drops it, and never changes sides by itself.
        expect(chat).to_contain_text("This chat is about Payments. WADE now shows Mobile app.")
        assert about.evaluate(chosen) == "Payments"
        web.once("dialog", lambda asked: asked.accept())
        chat.get_by_role("button", name="Ask about Mobile app").click()
        expect(chat).not_to_contain_text("Start with the fee.")
        assert about.evaluate(chosen) == "Mobile app"
        entry.fill("And here?")
        entry.press("Enter")
        expect(chat).to_contain_text("Start with the fee.")
        sent = ask.call_args.args[0].prompt
        assert TITLES["shared"] in sent and TITLES["web"] not in sent
        # Answers about a repository that has left go along only if the developer agrees.
        expect(web.locator("#view")).not_to_contain_text("Reading standup")
        cli("project", "add", "Mobile app", "blog")
        cli("project", "remove", "Mobile app", "shared")
        # This page has not heard of it yet, so WADE stops the question.
        entry.fill("And now?")
        entry.press("Enter")
        expect(chat).to_contain_text("The repositories of this project have changed.")
        expect(entry).to_have_value("And now?")
        web.keyboard.press("Escape")
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#view .queue")).to_contain_text(TITLES["blog"])
        asked = ask.call_count
        web.keyboard.press("Control+k")
        expect(chat).to_contain_text("Mobile app has other repositories now")
        entry.press("Enter")
        expect(entry).to_have_value("And now?")
        assert ask.call_count == asked
        chat.get_by_role("button", name="Continue this one").click()
        # Today can read again behind the open chat. After a failure, nobody knows the members.
        web.route("**/api/today", lambda route: route.fulfill(status=400, json={}))
        web.evaluate("document.querySelector('#refresh').click()")
        expect(web.locator("#notice")).to_contain_text("Refresh failed")
        web.unroute("**/api/today")
        entry.press("Enter")
        expect(chat).to_contain_text("Refresh first, so that this chat stays in Mobile app.")
        assert ask.call_count == asked
        web.keyboard.press("Escape")
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#view .queue")).to_contain_text(TITLES["blog"])
        web.keyboard.press("Control+k")
        entry.press("Enter")
        expect(chat.locator(".chat-reply")).to_have_count(2)
        assert ask.call_count == asked + 1


def test_a_chat_never_moves_to_another_repository_with_the_same_name(
    repos: None, project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    draft = {"project": "web", "title": "Show the fee", "body": "Show it early.", "labels": []}
    ask = Mock(return_value=test_ask_chat.reply(answer="Start with the fee.", draft=draft))
    monkeypatch.setattr(api, "ask", ask)
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=2) as web,  # A reading that fails and a question for another repository.
    ):
        ui.attended = True
        without_standup(web)
        expect(web.locator("#fresh")).to_contain_text("Updated")
        chat = web.locator("#chat")
        entry = chat.get_by_label("Message WADE")
        show(web, "web")
        web.keyboard.press("Control+k")
        entry.fill("What next?")
        entry.press("Enter")
        expect(chat).to_contain_text("Start with the fee.")
        # A failed reading takes the list of repositories away, and not the draft.
        web.route("**/api/today", lambda route: route.fulfill(status=400, json={}))
        web.evaluate("document.querySelector('#refresh').click()")
        expect(web.locator("#notice")).to_contain_text("Refresh failed")
        web.unroute("**/api/today")
        card = chat.locator("#chat-draft")
        card.get_by_role("button", name="Edit").click()
        expect(card.get_by_label("Description")).to_have_value("Show it early.")
        expect(card.locator("select").first).to_have_value("web")
        web.evaluate("document.querySelector('#refresh').click()")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(web.locator("#view")).not_to_contain_text("Reading standup")
        for name in ("web", "blog"):
            cli("repo", "remove", name)
        cli("repo", "add", str(project.parent / "blog"), "--as", "web")
        cli("repo", "add", str(project.parent / "web"), "--as", "another")
        # This page has not heard of it yet.
        entry.fill("And now?")
        entry.press("Enter")
        expect(chat).to_contain_text("web is another repository now. Refresh")
        web.keyboard.press("Escape")
        web.get_by_role("button", name="Refresh").click()
        expect(web.locator("#view")).to_contain_text("web is a different repository now")
        web.keyboard.press("Control+k")
        entry.press("Enter")
        expect(chat).to_contain_text("This chat is about the earlier one.")
        expect(card.locator("select").first).to_have_value("")
        expect(card.get_by_role("option", name="another")).to_have_count(1)
        card.get_by_role("button", name="Preview").click()
        expect(card).to_contain_text("Choose a destination for this draft again.")
        assert ask.call_count == 1
        web.once("dialog", lambda asked: asked.accept())
        chat.get_by_role("button", name="Start a new chat").click()
        entry.fill("And here?")
        entry.press("Enter")
        expect(chat).to_contain_text("Start with the fee.")
        sent = ask.call_args.args[0].prompt
        assert TITLES["blog"] in sent and "What next?" not in sent and TITLES["web"] not in sent


def test_a_terminal_question_written_in_an_empty_project_keeps_its_scope(
    repos: None, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    cli("project", "create", "Later")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        show(web, "Later")
        web.evaluate("location.hash = '/ask'")
        view = web.locator("#view")
        view.get_by_label("Your question").fill("What about the release?")
        start = view.get_by_role("button", name="Start terminal")
        expect(start).to_be_disabled()
        show(web, "web")
        expect(start).to_be_disabled()
        expect(view).to_contain_text("You wrote this about Later.")
        view.get_by_role("button", name="Ask about web").click()
        expect(start).to_be_enabled()


def test_an_unsent_question_never_moves_to_other_repositories(
    repos: None, project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    ask = Mock()
    monkeypatch.setattr(api, "ask", ask)
    cli("project", "create", "Payments", "web")
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        ui.attended = ui.hosts = True
        expect(web.locator("#fresh")).to_contain_text("Updated")
        view, chat = web.locator("#view"), web.locator("#chat")
        entry = chat.get_by_label("Message WADE")
        show(web, "Payments")
        web.keyboard.press("Control+k")
        entry.fill("What blocks the fee?")
        web.keyboard.press("Escape")
        expect(view).not_to_contain_text("Reading standup")
        cli("project", "add", "Payments", "blog")
        web.get_by_role("button", name="Refresh").click()
        expect(view.locator(".queue")).to_contain_text(TITLES["blog"])
        expect(view).not_to_contain_text("Reading standup")
        web.keyboard.press("Control+k")
        for send in ("Terminal", "Send"):
            chat.get_by_role("button", name=send).click()
            expect(chat).to_contain_text("Payments has other repositories now")
        assert not ask.called
        chat.get_by_role("button", name="Continue this one").click()
        chat.get_by_role("button", name="Terminal").click()
        # The page with the terminal keeps the same promise.
        start = view.get_by_role("button", name="Start terminal")
        expect(view.get_by_label("Your question")).to_have_value("What blocks the fee?")
        expect(start).to_be_enabled()
        cli("project", "remove", "Payments", "blog")
        web.get_by_role("button", name="Refresh").click()
        expect(view).to_contain_text("Payments has other repositories now.")
        expect(start).to_be_disabled()
        view.get_by_role("button", name="Ask about it as it is now").click()
        expect(start).to_be_enabled()
        # Neither does another choice in the header.
        show(web, "web")
        expect(view).to_contain_text("You wrote this about Payments.")
        expect(start).to_be_disabled()
        view.get_by_role("button", name="Ask about web").click()
        expect(start).to_be_enabled()
        # A name can stand for another repository before this page hears of it.
        view.get_by_label("Repositories").select_option(label="shared")
        for name in ("shared", "blog"):
            cli("repo", "remove", name)
        cli("repo", "add", str(project.parent / "blog"), "--as", "shared")
        start.click()
        expect(view).to_contain_text("shared is another repository now. Refresh, then ask again.")
        web.on("dialog", lambda asked: asked.accept())


def test_a_deleted_or_empty_project_shows_nothing_instead_of_everything(
    repos: None, tab: Any
) -> None:
    cli("project", "create", "Payments", "api")
    cli("project", "create", "Later")
    payments = repo_groups.find("Payments").id
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        show(web, "Later")
        expect(view).to_contain_text("Later has no repositories yet")
        expect(view.locator(".queue")).to_have_count(0)
        # Everything is hidden here, so it says how much of it waits.
        expect(view).to_contain_text("4 more items for you outside this view")
        web.evaluate("location.hash = '/standup'")
        expect(view).to_contain_text("Later has no repositories yet")
        expect(view).not_to_contain_text("outside this view")
        web.evaluate("location.hash = '/'")
        # Let the scoped read finish before removing what it was approved to read.
        with web.expect_response(
            lambda reply: (
                reply.url.endswith("/api/standup")
                and (reply.request.post_data_json.get("group") or "").startswith(payments + ".")
            )
        ) as standup:
            show(web, "Payments")
        assert standup.value.ok
        expect(view.locator(".queue")).to_contain_text(TITLES["api"])
        cli("project", "delete", "Payments")
        web.reload()
        expect(view).to_contain_text("Payments no longer exists")
        expect(view).to_contain_text("4 more items for you outside this view")
        for title in TITLES.values():
            expect(view).not_to_contain_text(title)
        # Another file problem says so. It never empties the page by itself.
        file = Path.home() / ".wade/personal/projects.json"
        file.write_text("broken")
        web.reload()
        expect(view).to_contain_text("The file was preserved")
        view.get_by_role("button", name="Show all repositories").click()
        expect(view.locator(".queue")).to_contain_text(TITLES["blog"])


def test_projects_are_made_changed_and_deleted_on_their_page(repos: None, tab: Any) -> None:
    # One name is taken on purpose.
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        web.get_by_role("button", name="Change what WADE shows").click()
        web.get_by_role("button", name="Manage projects").click()
        view.get_by_role("button", name="New project").click()
        form = view.locator(".project-form")
        form.get_by_label("Name").fill("Payments")
        for name in ("api", "shared"):
            form.get_by_role("checkbox", name=name).check()
        form.get_by_role("radio", name="Violet").check()
        form.get_by_role("button", name="Create project").click()
        card = view.get_by_role("region", name="Payments")
        expect(card.locator(".tree li")).to_have_count(2)
        expect(card).to_contain_text("2 repositories")
        made = repo_groups.find("Payments")
        assert made.color == "violet" and len(made.repositories) == 2
        # Start from a repository without a project. What someone typed stays until they agree.
        view.get_by_role("button", name="New project").click()
        form.get_by_label("Name").fill("Half")
        web.once("dialog", lambda asked: asked.dismiss())
        view.get_by_role("button", name="blog").click()
        expect(form.get_by_label("Name")).to_have_value("Half")
        web.once("dialog", lambda asked: asked.accept())
        view.get_by_role("button", name="blog").click()
        expect(form.get_by_role("checkbox", name="blog")).to_be_checked()
        form.get_by_label("Name").fill("payments")
        form.get_by_role("button", name="Create project").click()
        expect(form).to_contain_text("Each project needs its own name")
        form.get_by_label("Name").fill("Side projects")
        form.get_by_role("checkbox", name="shared").check()
        form.get_by_role("button", name="Create project").click()
        expect(view.get_by_role("region", name="Side projects")).to_be_visible()
        # A terminal can add a repository while the form is open. Saving keeps it.
        card.get_by_role("button", name="Edit").click()
        cli("project", "add", "Payments", "web")
        form.get_by_label("Name").fill("Checkout")
        form.get_by_role("checkbox", name="shared").uncheck()
        form.get_by_role("button", name="Save").click()
        renamed = view.get_by_role("region", name="Checkout")
        expect(renamed.locator(".tree li")).to_have_count(2)
        expect(renamed).to_contain_text("web")
        assert repo_groups.find("Checkout").id == made.id
        renamed.get_by_role("button", name="Checkout").click()
        expect(web.locator("#title")).to_have_text("Today")
        expect(web.locator("#scope")).to_contain_text("Checkout")
        expect(view.locator(".queue")).not_to_contain_text(TITLES["shared"])
        expect(view).not_to_contain_text("Reading standup")
        web.get_by_role("button", name="Change what WADE shows").click()
        web.get_by_role("button", name="Manage projects").click()
        renamed.get_by_role("button", name="Edit").click()
        # It names what goes away, not what someone began to type.
        form.get_by_label("Name").fill("Unsaved")
        form.get_by_role("button", name="Delete…").click()
        expect(form).to_contain_text("Delete Checkout?")
        form.get_by_role("button", name="Delete project").click()
        expect(renamed).to_have_count(0)
        assert [g.name for g in repo_groups.load().projects] == ["Side projects"]
        web.locator("[data-page=today]").click()
        expect(view).to_contain_text("Checkout no longer exists")


def test_a_repository_scope_does_not_follow_its_alias_to_another_checkout(
    repos: None, tab: Any
) -> None:
    replacement = personal.by_alias("web").root
    mark = repo_groups.mark([personal.by_alias("api")])
    requests: list[Request] = []
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, requests=requests) as web,
    ):
        view = web.locator("#view")
        expect(web.locator("#fresh")).to_contain_text("Updated")
        with web.expect_request(
            lambda request: (
                request.url.endswith("/api/standup") and request.post_data_json.get("mark") == mark
            )
        ):
            show(web, "api")
        # The saved, refreshed and filtered views can all be reading the old alias.
        # Finish those reports before reassigning it, regardless of response order.
        for request in requests:
            if request.url.endswith("/api/standup"):
                response = request.response()
                assert response is not None and response.ok
        expect(view.locator(".queue")).to_contain_text(TITLES["api"])
        cli("repo", "remove", "api")
        cli("repo", "remove", "web")
        cli("repo", "add", str(replacement), "--as", "api")
        web.reload()
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(view).to_contain_text("api is a different repository now")
        expect(view).not_to_contain_text(TITLES["web"])
        web.evaluate("(hash) => { location.hash = hash; }", f"/task/api/7/{mark}")
        expect(view).to_contain_text("This task link belongs to an earlier repository.")
        web.locator("[data-page=today]").click()
        show(web, "api")
        expect(view.locator(".queue")).to_contain_text(TITLES["web"])


def test_a_marked_private_link_cannot_expand_to_changed_project_membership(
    repos: None, tab: Any
) -> None:
    cli("project", "create", "Payments", "api")
    first = repo_groups.bound("Payments")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui):
        ui.url += "." + first
        cli("project", "add", "Payments", "web")
        with tab(ui) as web:
            view = web.locator("#view")
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(view).to_contain_text("Payments has different repositories now")
            expect(view).not_to_contain_text(TITLES["web"])
            show(web, "Payments")
            expect(view).to_contain_text(TITLES["web"])


def test_the_link_can_start_with_a_project_and_one_repository_stays_a_boundary(
    repos: None, tab: Any
) -> None:
    cli("project", "create", "Payments", "api", "web")
    first = repo_groups.find("Payments").id
    checkout = personal.by_alias("web").root
    base = git("-C", str(checkout), "branch", "--show-current")
    config = checkout / ".wade.yml"
    config.write_text(
        f"version: 3\nproject: {{base_branch: {base}}}\nai: {{default_tool: codex}}\n"
    )
    git("-C", str(checkout), "add", ".wade.yml")
    git(
        "-C",
        str(checkout),
        "-c",
        "user.name=WADE test",
        "-c",
        "user.email=test@wade.dev",
        "commit",
        "-qm",
        "Configure a plan base",
    )
    origin = checkout.parent / "web-origin.git"
    git("clone", "-q", "--bare", str(checkout), str(origin))
    git("-C", str(checkout), "config", f"url.{origin}.insteadOf", "https://github.com/acme/web")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui):
        ui.url += "." + first
        with tab(ui) as web:
            view = web.locator("#view")
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(web.locator("#scope")).to_contain_text("Payments")
            assert first not in web.url
            # A new task needs a choice, because more than one repository is in view.
            web.locator("[data-page=plans]").click()
            view.get_by_role("button", name="New plan").click()
            expect(view.get_by_label("Repository")).to_have_value("")
            with web.expect_response(
                lambda reply: (
                    reply.url.endswith("/api/plans")
                    and reply.request.post_data_json.get("action") == "form"
                )
            ) as form:
                show(web, "web")
            assert form.value.ok, form.value.text()
            assert form.value.json()["project"] == "web"
            expect(view.get_by_label("Repository")).to_have_value("web")
            web.locator("[data-page=today]").click()
            show(web, "All repositories")
            web.reload()
            expect(web.locator("#fresh")).to_contain_text("Updated")
            expect(web.locator("#scope")).to_contain_text("All repositories")
    with CockpitServer("api", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(web.locator("#scope")).to_be_hidden()
        expect(web.locator("#view .queue")).not_to_contain_text(TITLES["web"])


def test_tasks_ownership_is_personal_across_launches_and_does_not_change_today(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team, list_id: work}}\n"
    )
    git("add", ".wade.yml")
    git("commit", "-qm", "Use ClickUp")
    monkeypatch.setenv("CLICKUP_API_TOKEN", "private")
    tasks = [
        {
            "team_id": "team",
            "list": {"id": "work"},
            "id": str(index),
            "name": title,
            "status": {"status": "Open", "type": "open"},
            "assignees": [{"id": person} for person in assigned],
            "creator": {"id": creator},
        }
        for index, (title, assigned, creator) in enumerate(
            [
                ("Assigned only", [17, "42"], 17),
                ("Created only", [17], 42),
                ("Both roles", [42], "42"),
                ("Open seat", [], 42),
                ("Someone else", [17], 17),
                ("Team only", [], 17),
            ],
            1,
        )
    ]

    tasks[-1]["group_assignees"] = [{"id": 42}]

    def get(path: str, **kwargs: object) -> dict[str, object]:
        if path == "/api/v2/user":
            return {"user": {"id": 42}}
        assert path in ("/api/v2/list/work/task", "/api/v2/team/team/task")
        return {"tasks": tasks}

    monkeypatch.setattr(HTTPClient, "get", Mock(side_effect=get))
    cli("repo", "add", "--as", "demo")
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Tasks", exact=True).click()
        owner = web.get_by_role("combobox", name="Ownership")
        titles = web.locator(".task-list .work-title")
        expect(owner.locator("option")).to_have_text(
            [
                "All tasks",
                "Assigned to me",
                "Created by me",
                "Assigned to or created by me",
                "Unassigned",
            ]
        )
        expect(owner).to_have_value("mine")
        expect(titles).to_have_text(["Assigned only", "Created only", "Both roles", "Open seat"])
        owner.select_option(label="Assigned to me")
        expect(titles).to_have_text(["Assigned only", "Both roles"])
        owner.select_option(label="Created by me")
        expect(titles).to_have_text(["Created only", "Both roles", "Open seat"])
        web.get_by_label("Filter this list").fill("Both")
        expect(titles).to_have_text(["Both roles"])
        web.get_by_role("button", name="Clear filters").click()
        expect(owner).to_have_value("created")
        with web.expect_response(
            lambda r: (
                r.url.endswith("/api/tasks")
                and r.request.post_data_json.get("ownership") == "unassigned"
            )
        ):
            owner.select_option(label="Unassigned")
        expect(titles).to_have_text(["Open seat"])
        web.reload()
        expect(owner).to_have_value("unassigned")
        expect(titles).to_have_text(["Open seat"])
        with web.expect_response("**/api/tasks"):
            owner.select_option(label="All tasks")
        expect(titles).to_have_count(6)
        # A different tab can change the personal preference between visits.
        web.get_by_role("button", name="Today", exact=True).click()
        saved = Path.home() / ".wade/personal/task-filters.json"
        saved.write_text(json.dumps({"ownership": "assigned"}))
        web.get_by_role("button", name="Tasks", exact=True).click()
        expect(owner).to_have_value("assigned")
        expect(titles).to_have_text(["Assigned only", "Both roles"])
        with web.expect_response("**/api/tasks"):
            owner.select_option(label="All tasks")
        expect(titles).to_have_count(6)
    # A new server uses a new port and a new tab, with no prior browser storage.
    with CockpitServer("demo", offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        expect(web.locator("#fresh")).to_contain_text("Updated")
        expect(web.locator("#view")).to_contain_text("Assigned only")
        expect(web.locator("#view")).not_to_contain_text("Created only")
        web.get_by_role("button", name="Tasks", exact=True).click()
        expect(web.get_by_label("Ownership")).to_have_value("all")
        expect(web.locator(".task-list .work-title")).to_have_count(6)
        web.set_viewport_size({"width": 375, "height": 800})
        expect(web.get_by_label("Ownership")).to_be_visible()
        assert web.evaluate("document.documentElement.scrollWidth <= innerWidth")
    saved = Path.home() / ".wade/personal/task-filters.json"
    assert json.loads(saved.read_text()) == {"ownership": "all"}


def test_tasks_filter_loaded_lists_priorities_dates_and_statuses(repos: None, tab: Any) -> None:
    day = datetime.now().astimezone().date()
    calls = []

    def read(route: Route) -> None:
        request = route.request.post_data_json
        name = request["project"]
        calls.append(request)
        base = {
            "labels": ["bug"],
            "work": "task-" + name,
            "state": "open",
            "updated": day.isoformat() + "T15:00:00Z",
        }
        rows = {
            "api": [
                dict(
                    base,
                    id="a0",
                    label="PAY-42",
                    title="Fix recurring payments",
                    status="Building",
                    stage="in_progress",
                    priority="High",
                    due=(day - timedelta(days=1)).isoformat(),
                ),
                dict(
                    base,
                    id="b1",
                    label="PAY-43",
                    title="Check refunds",
                    status="In review",
                    stage="in_review",
                    priority="Low",
                    due=day.isoformat(),
                ),
            ],
            "web": [
                dict(
                    base,
                    id="007",
                    label="#007",
                    title="Show tax breakdown",
                    status="Blocked",
                    stage="blocked",
                    priority="Urgent",
                ),
            ],
        }
        route.fulfill(
            json={
                "project": name,
                "tracker": "ClickUp",
                "list_name": "Checkout " + name,
                "tasks": rows.get(name, []),
                "more": name == "api" and request["limit"] == 50,
            }
        )

    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        web.route("**/api/tasks", read)
        # The initial online refresh can legitimately reread every repository.
        # Count only the requests made after it settles.
        expect(web.locator("#fresh")).to_contain_text("Updated")
        web.get_by_role("button", name="Tasks", exact=True).click()
        rows = web.locator(".task-list .work")
        expect(rows).to_have_count(3)
        expect(web.locator(".task-results")).to_contain_text("3 of 3 tasks")
        count = len(calls)
        web.get_by_label("Sort by", exact=True).select_option("priority")
        expect(rows.first).to_contain_text("Show tax breakdown")
        web.get_by_label("Sort by", exact=True).select_option("due")
        expect(rows.first).to_contain_text("Overdue")
        expect(rows.last).to_contain_text("Show tax breakdown")
        web.get_by_label("List or repository").select_option("api")
        expect(rows).to_have_count(2)
        web.get_by_label("Status", exact=True).select_option("Building")
        web.get_by_label("Priority", exact=True).select_option("High")
        web.get_by_label("Due date", exact=True).select_option("late")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("PAY-42")
        web.get_by_label("Due date", exact=True).select_option("today")
        expect(rows).to_have_count(0)
        web.get_by_role("button", name="Clear filters").click()
        expect(rows).to_have_count(3)
        assert len(calls) == count
        web.get_by_role("button", name="Load more", exact=True).click()
        expect(web.locator(".task-results")).not_to_contain_text("Partial list")
        expect(rows).to_have_count(3)
        assert calls[-1]["limit"] == 100
        web.set_viewport_size({"width": 375, "height": 812})
        assert web.evaluate("document.documentElement.scrollWidth <= innerWidth")
        expect(web.locator(".task-facets")).to_be_hidden()
        web.get_by_role("button", name="Filters and sort").click()
        expect(web.locator(".task-facets")).to_be_visible()
        web.get_by_label("Filter this list").fill("PAY-42")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("Building")

"""Tasks, launch options and existing work from the page. Actions run here, where fixtures apply."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.integration import test_adopt, test_jobs, test_questions
from tests.integration.delivery_project import fake_writer, git
from tests.integration.test_adopt import original
from tests.integration.test_delivery import SUBMIT, Host, change_base, invoke
from tests.integration.test_plan_publication import tracker
from tests.integration.test_questions import QUESTION, Discussion, park
from wade.models.activity import Exclusions
from wade.models.cockpit_launch import Selected
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.task import Task
from wade.providers import delivery as github
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import (
    approval,
    cockpit_targets,
    delivery_preview,
    job_worker,
    jobs,
    personal,
    repo_groups,
)
from wade.services.delivery import adoption, records
from wade.services.delivery.records import DeliveryError
from wade.ui import prompts

host = test_jobs.host
page = test_jobs.page
source = test_adopt.source
discussion = test_questions.discussion
RULES = "recipes: {defaults: {pr_review: {bots: [codex]}}}\n"


class Tab:
    """One tab. Each action answers its questions in order and keeps what it showed."""

    def __init__(self, page: test_jobs.Page, monkeypatch: pytest.MonkeyPatch) -> None:
        self.page = page
        self.patch = monkeypatch
        self.asked: list[tuple[str, dict[str, str]]] = []

    def ask(self, route: str, **values: Any) -> dict[str, Any]:
        if route == "tasks":
            values.setdefault("mark", repo_groups.mark([personal.by_alias(values["project"])]))
        reply = self.page.tab.post("/api/" + route, json=values)
        assert reply.status_code in (200, 400), reply.text
        body: dict[str, Any] = reply.json()
        return body

    def act(self, route: str, *answers: bool, **values: Any) -> dict[str, Any]:
        started = self.ask(route, **values)
        assert started.get("job"), started
        return self.run(started["job"], *answers)

    def run(self, job_id: str, *answers: bool) -> dict[str, Any]:
        replies = iter(answers)
        self.asked = []

        def confirm(question: str, default: bool = False, details: str = "") -> bool:
            job = jobs.current()
            assert job
            asked = f"{question}\n{details}".strip()  # The page shows both.
            self.asked.append((asked, {fact.label: fact.value for fact in job.facts}))
            return next(replies)

        with self.patch.context() as fake:
            fake.setattr(prompts, "confirm", confirm)
            job_worker.main(str(personal.by_alias("client").common_dir), job_id)
        assert len(self.asked) == len(answers), self.asked
        return self.page.job(job_id)

    def control(self, kind: str) -> str:
        cards = self.page.tab.post("/api/today").raise_for_status().json()["cards"]
        found = [c["id"] for card in cards for c in card["controls"] if c["kind"] == kind]
        return str(found[0])

    def task(self, number: str) -> dict[str, Any]:
        return self.ask("tasks", action="read", project="client", task=number)


@pytest.fixture
def tab(page: test_jobs.Page, monkeypatch: pytest.MonkeyPatch) -> Iterator[Tab]:
    monkeypatch.setattr(approval, "under_agent", lambda: False)
    monkeypatch.setattr(job_worker, "under_agent", lambda: False)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    page.tab.post("/api/today").raise_for_status()
    yield Tab(page, monkeypatch)


def test_find_read_and_start_a_task_that_today_does_not_show(host: Host, tab: Tab) -> None:
    other = tracker(host).create_task("Explain retries", "Say why.\n\n**Depends on:** #42", [])
    listed = tab.ask("tasks", action="list", project="client")
    assert {"42", other.id} <= {task["id"] for task in listed["tasks"]} and not listed["more"]
    assert listed["tracker"] == "Markdown tasks"
    found = tab.task(f" {other.id} ")
    assert found["body"].startswith("Say why.") and found["depends_on"] == ["#42"]
    assert tab.task("#42")["task"]["id"] == "42"  # As the list shows it.
    # The same task keeps its button when another tab reads it again.
    assert found["target"] and tab.task(other.id)["target"] == found["target"]
    begun = tab.ask("launch", action="start", target=found["target"])
    job = tab.page.job(begun["job"])
    assert job["subject"] == f"#{other.id} · Explain retries" and job["work"]
    assert tab.ask("launch", action="start", target=found["target"])["job"] == begun["job"]
    changed = {"recipe": "quick-fix"}
    busy = tab.ask("launch", action="start", target=found["target"], choice=changed)
    assert "Finish it first" in busy["message"]
    tracker(host).close_task(other.id)
    assert tab.task(other.id)["target"] is None
    assert tab.task("9999")["message"]
    assert "Refresh" in tab.ask("launch", action="start", target="0" * 32)["message"]
    assert "Check" in tab.ask("launch", action="start", target="x", path="/tmp")["message"]


def test_create_a_task_once_and_open_it(
    host: Host, tab: Tab, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The joined emoji holds an invisible character that is not a line break.
    draft = {
        "title": "Explain retries \U0001f469\u200d\U0001f4bb",
        "body": "Say why.",
        "labels": ["docs"],
    }
    before = len(tracker(host).list_tasks())
    declined = tab.act("tasks", False, action="create", project="client", draft=draft)
    assert declined["state"] == "stopped" and len(tracker(host).list_tasks()) == before
    done = tab.act("tasks", True, action="create", project="client", draft=draft)
    [(question, facts)] = tab.asked
    assert "Create" in question and facts["Description"] == "Say why." and facts["Labels"] == "docs"
    assert done["state"] == "done" and done["task"] and "Explain retries" in done["message"]
    assert tab.task(done["task"])["task"]["labels"] == ["docs"]
    assert len(tracker(host).list_tasks()) == before + 1
    bad = {"title": "Two\nlines"}
    refused = tab.ask("tasks", action="create", project="client", draft=bad)
    assert "one line" in refused["message"]

    create = MarkdownIssueProvider.create_task

    def lose_reply(self: MarkdownIssueProvider, *args: Any, **kwargs: Any) -> Task:
        create(self, *args, **kwargs)
        raise OSError("lost response")

    monkeypatch.setattr(MarkdownIssueProvider, "create_task", lose_reply)
    lost = tab.act("tasks", True, action="create", project="client", draft=draft)
    assert lost["state"] == "failed" and lost["message"]
    # Text typed on the page stays in a private file, never in the record.
    common = personal.by_alias("client").common_dir
    assert "Say why." not in jobs.load(common, lost["id"]).request.model_dump_json()


def test_launch_options_match_the_terminal_and_are_checked_again(
    host: Host, tab: Tab, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules = (host.root / ".wade.yml").read_text() + RULES
    change_base(host, ".wade.yml", rules)
    assert tab.ask("launch", action="options", target=tab.control("start"))["recipes"]
    target = tab.task("42")["target"]
    offer = tab.ask("launch", action="options", target=target)
    assert offer["recipe"] == "quick-fix" and "feature" in offer["recipes"]
    assert "codex" in offer["reviewers"] and not offer["may_skip_plan"]
    assert {fact["label"] for fact in offer["facts"]} >= {"Task", "Recipe", "Writer"}
    stages = {stage["key"]: stage for stage in offer["stages"]}
    assert stages["write"]["tools"] == ["claude"] and stages["plan"]["state"] == "skipped"
    assert "digest" not in str(offer) and "attempts" not in offer
    planned = tab.ask("launch", action="options", target=target, recipe="feature")
    assert planned["recipe"] == "feature" and planned["may_skip_plan"]
    brief = {"recipe": "feature", "use_brief": True}
    assert tab.ask("launch", action="options", target=target, **brief)["use_brief"]
    assert "recipe" in tab.ask("launch", action="options", target=target, recipe="gone")["message"]

    fake_writer(host.root, monkeypatch, f"echo fix > fix.py\n{SUBMIT} > ../first\n")
    asked = {"recipe": "feature", "use_brief": True, "reviewers": "somebody-else"}
    stopped = tab.act("launch", action="start", target=target, choice=asked)
    assert stopped["state"] == "failed" and "reviewers changed" in stopped["message"]
    assert not records.history(host.root / ".git")
    done = tab.act("launch", False, action="start", target=target, choice=brief)
    [(question, facts)] = tab.asked
    assert "Start feature" in question and "work from the brief" in facts["Plan"]
    assert done["state"] in ("done", "stopped") and "declined" in done["message"]


def test_without_a_terminal_the_page_hands_over_the_same_choices(tab: Tab) -> None:
    tab.page.server.launches = False
    target = tab.task("42")["target"]
    choice = {"recipe": "feature", "use_brief": True, "moves": []}
    shown = tab.ask("launch", action="start", target=target, choice=choice)
    assert not shown["job"]
    assert "wade implement --recipe feature --use-brief --edit -- 42" in shown["command"]
    assert "optional actions again" in shown["message"]
    tab.page.server.offline = True
    assert "online" in tab.ask("launch", action="start", target=target)["message"]
    assert "online" in tab.task("42")["message"]


def test_exclusions_reach_every_task_route(host: Host, tab: Tab) -> None:
    (host.root / "personal.md").write_text(
        "## #42 Personal task\n\n## #43 Keep visible\n\n## #44 Hidden locally\n"
    )
    tracker_args = ("--provider", "markdown", "--tasks-file", "personal.md")
    invoke("repo", "add", "--as", "client", *tracker_args, "--exclude-task", "44")

    def titles(purpose: str) -> dict[str, str]:
        page = tab.ask("tasks", action="list", project="client", purpose=purpose)
        return {task["id"]: task["title"] for task in page["tasks"]}

    assert titles("project")["42"] == "Duplicate retries"
    assert titles("link") == {"42": "Personal task", "43": "Keep visible"}
    target = tab.task("42")["target"]
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + "\nexclude: {tasks: ['42']}\n")
    assert "42" not in titles("project")
    assert titles("link") == {"43": "Keep visible"}
    assert "excluded" in tab.task("42")["message"]
    for request in ({"action": "options"}, {"action": "start"}):
        assert "excluded" in tab.ask("launch", target=target, **request)["message"]


def test_a_clickup_task_follows_the_list_filter(tab: Tab, monkeypatch: pytest.MonkeyPatch) -> None:
    project = personal.by_alias("client")
    key = TaskKey(provider=ProviderID.CLICKUP, scope="team", task_id="001Ab/z")
    planned = Selected(
        project=project, key=key, custom_id=None, list_id=None, subject="Pay", work="", accepted="a"
    )
    # The saved plan names no list. The task can move until the developer starts it.
    homes = iter(["work", "pay"])
    monkeypatch.setattr(
        delivery_preview, "resolve_task", lambda *args: (None, key, "PAY-1", next(homes))
    )
    rules = Exclusions(lists=("pay",))
    monkeypatch.setattr(personal, "exclusions", lambda _: rules)
    found = cockpit_targets.check(planned)
    assert (found.list_id, found.custom_id) == ("work", "PAY-1")
    with pytest.raises(personal.PersonalError, match="excluded"):
        cockpit_targets.check(planned)

    # A new task's action follows the filter for the list it went to.
    draft = {"title": "Explain payouts"}
    started = tab.ask("tasks", action="create", project="client", draft=draft)["job"]

    def shown(created_list: str) -> str:
        job = jobs.load(project.common_dir, started)
        job.created_task, job.created_list = key, created_list
        job.created_custom_id = "PAY-1"
        jobs.save(job)
        return str(tab.page.job(started)["subject"])

    assert shown("work") == "Explain payouts" and shown("pay") == "Excluded work"
    rules = Exclusions(tasks=("PAY-1",))
    assert shown("work") == "Excluded work"


def test_deliver_existing_work_from_its_card(source: Host, tab: Tab) -> None:
    root = source.root
    git(root, "add", "fix.py")
    git(root, "commit", "-m", "fix: begin in a separate editor")
    (root / "fix.py").write_text("final\n")
    before = original(root)
    target = tab.control("adopt")
    read = {"action": "adoption", "target": target, "task": "42"}
    offer = tab.ask("launch", **read)
    assert offer["branch"] == "manual" and offer["base"] == "integration" and not offer["pr"]
    assert "begin in a separate editor" in offer["commits"]["shown"][0]
    assert offer["paths"] == {"total": 1, "shown": ["fix.py"]}
    assert offer["uncommitted"]["total"] and "42" in offer["task"] and not offer["proposed"]
    assert "+final" not in str(offer)  # The lines arrive when someone asks for them.
    [file] = tab.ask("launch", **{**read, "action": "changes", "seen": offer["seen"]})["files"]
    assert file["path"] == "fix.py" and "+final" in file["hunks"][0]["lines"]

    begin = {**read, "action": "adopt", "seen": offer["seen"]}
    (root / "fix.py").write_text("later\n")
    assert "changed since you read it" in tab.ask("launch", **begin)["message"]
    (root / "fix.py").write_text("final\n")
    job = tab.ask("launch", **begin)["job"]
    (root / "fix.py").write_text("while waiting\n")
    late = tab.run(job)
    assert late["state"] == "failed" and "changed since you read it" in late["message"]
    (root / "fix.py").write_text("final\n")
    done = tab.act("launch", True, **begin)
    [(question, facts)] = tab.asked
    assert "Start a writer only for repairs" in question
    assert facts["Existing work"].startswith("manual at") and "fix.py" in facts["Files"]
    assert done["state"] == "done" and "/pull/107" in done["message"], done
    assert original(root) == before
    saved = source.saved()
    assert saved.adoption and (saved.checkout / "fix.py").read_text() == "final\n"


def test_existing_work_can_get_a_task_of_its_own(
    source: Host, tab: Tab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github, "find", lambda *_: None)
    target = tab.control("adopt")
    read = {"action": "adoption", "target": target, "title": "Limit retries"}
    offer = tab.ask("launch", **read)
    assert offer["proposed"]["title"] == "Limit retries" and not offer["task"]
    choice = {"recipe": "quick-fix"}
    begin = {**read, "action": "adopt", "seen": offer["seen"], "choice": choice}
    before = len(tracker(source).list_tasks())
    # An outdated choice stops before the tracker gets a task for it.
    old = {**begin, "choice": {**choice, "reviewers": "somebody-else"}}
    stopped = tab.act("launch", **old)
    assert stopped["state"] == "failed" and "reviewers changed" in stopped["message"]
    kept = tab.act("launch", False, **begin)
    assert kept["state"] == "stopped" and "No task created" in kept["message"]
    assert len(tracker(source).list_tasks()) == before
    # The task and the delivery are separate decisions.
    done = tab.act("launch", True, False, **begin)
    (first, facts), (second, second_facts) = tab.asked
    assert "Limit retries" in facts["New task"] and "Create" in first and "Start " in second
    assert "Limit retries" in second_facts["Task"]
    # The base can use another tracker than this project's Tasks page.
    assert not done["task"] and len(tracker(source).list_tasks()) == before + 1
    assert not records.history(source.root / ".git")


def test_ask_on_github_from_a_parked_task(
    host: Host, discussion: Discussion, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_cockpit_actions import browser
    from wade.services.cockpit_server import CockpitServer

    park(host, monkeypatch)
    test_jobs.test_delivery_status.register(monkeypatch)
    test_jobs.test_delivery_status.github_view(host, monkeypatch)
    monkeypatch.setattr(approval, "confirm_action", test_jobs._CONFIRM)
    monkeypatch.setattr(approval, "under_agent", lambda: False)
    monkeypatch.setattr(job_worker, "under_agent", lambda: False)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as client:
        ui.launches = True
        tab = Tab(test_jobs.Page(ui, client), monkeypatch)
        control = tab.control("ask")
        ui.launches = False
        shown = tab.ask("action", id=control, recipient="alex")
        assert "--ask alex" in shown["command"]
        ui.launches = True
        assert client.post("/api/action", json={"id": control}).status_code == 400
        kept = tab.act("action", False, id=control, recipient="alex")
        assert "kept local" in kept["message"] and not discussion.comments
        done = tab.act("action", True, id=tab.control("ask"), recipient="alex")
        [(question, _)] = tab.asked
        assert QUESTION in question and "@alex" in question
        assert "Posted" in done["message"] and len(discussion.comments) == 1
        kinds = [
            c["kind"]
            for card in client.post("/api/today").json()["cards"]
            for c in card["controls"]
        ]
        assert "ask" not in kinds  # Resume checks for the reply. Nothing is posted twice.


def test_task_snoozes_are_local_exact_and_expire(host: Host, tab: Tab) -> None:
    file = host.root / "ISSUES.md"
    file.write_text(file.read_text() + "\n## #76 Other\n\n## #77 More\n\n## #78 Old task\n\n")
    before = file.read_bytes()

    def listed(state: str, limit: int = 1) -> dict[str, Any]:
        return tab.ask(
            "tasks", action="list", project="client", purpose="browse", state=state, limit=limit
        )

    def delay(number: str, work: str) -> dict[str, Any]:
        return tab.ask(
            "tasks", action="snooze", project="client", task=number, work=work, duration="tomorrow"
        )

    first = listed("open")["tasks"][0]
    assert "message" in delay("78", first["work"])
    assert delay(first["id"], first["work"])["until"] == str(date.today() + timedelta(days=1))
    assert listed("open")["tasks"][0]["id"] != first["id"]
    delay("78", tab.task("78")["task"]["work"])
    assert listed("snoozed")["more"]
    assert {row["id"] for row in listed("snoozed", 2)["tasks"]} == {first["id"], "78"}
    assert tab.ask("tasks", action="list", project="client")["tasks"][0]["id"] == first["id"]
    assert file.read_bytes() == before
    snoozes = Path.home() / ".wade/personal/task-snoozes.json"
    saved = snoozes.read_text()
    assert first["title"] not in saved and str(host.root) not in saved
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + "\nexclude: {tasks: ['78']}\n")
    assert [row["id"] for row in listed("snoozed", 5)["tasks"]] == [first["id"]]
    snoozes.write_text(saved.replace(str(date.today() + timedelta(days=1)), str(date.today())))
    assert not listed("snoozed")["tasks"]
    assert listed("open")["tasks"][0]["id"] == first["id"]


def test_open_tasks_include_those_in_progress_and_respect_the_tracker_filter(
    host: Host, tab: Tab
) -> None:
    file = host.root / "ISSUES.md"
    file.write_text(
        file.read_text() + "\n## #77 Half done\n\n<!-- wade\nstate: in_progress\n"
        "priority: high\ndue: 2030-12-01\n-->\n\nMore.\n"
    )
    git(host.root, "commit", "-qam", "Track")
    listed = tab.ask("tasks", action="list", project="client")["tasks"]
    [row] = [t for t in listed if t["id"] == "77"]
    assert row["state"] == "in_progress" and row["status"] == "In progress"
    assert row["priority"] == "High" and row["due"] == "2030-12-01"
    limited = tab.ask("tasks", action="list", project="client", limit=1)
    assert limited["more"] and len(limited["tasks"]) == 1
    assert "message" in tab.ask("tasks", action="list", project="client", limit=251)
    assert "Half done" in invoke("task", "list")
    done = tab.ask("tasks", action="list", project="client", state="closed")["tasks"]
    assert "77" not in {t["id"] for t in done}

    # A filter that is not committed yet withholds the whole file, also by exact ID.
    draft = {"title": "Explain retries"}
    waiting = tab.ask("tasks", action="create", project="client", draft=draft)["job"]
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + "\nexclude: {paths: ['ISSUES.md']}\n")
    for request in ({"action": "list"}, {"action": "read", "task": "42"}):
        refused = tab.ask("tasks", project="client", **request)
        assert "exclu" in refused["message"].lower(), refused
    before = file.read_text()
    late = tab.run(waiting)
    assert late["state"] == "failed" and file.read_text() == before


def test_existing_work_offers_another_task_or_recipe(
    source: Host, tab: Tab, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tab.control("adopt")
    inspect = adoption.inspect

    def closes_an_issue(path: Path, task_id: str | None, **options: Any) -> adoption.Offer:
        if not task_id:
            raise DeliveryError("This PR already closes #42. Choose that task.")
        return inspect(path, task_id, **options)

    monkeypatch.setattr(adoption, "inspect", closes_an_issue)
    read = {"action": "adoption", "target": target}
    refused = tab.ask("launch", **read)
    assert "Choose that task" in refused["problem"] and "quick-fix" in refused["recipes"]
    assert "42" in tab.ask("launch", **read, task="42", recipe="quick-fix")["task"]


def test_an_exclusion_covers_the_task_named_for_existing_work(source: Host, tab: Tab) -> None:
    other = tracker(source).create_task("Private plans", "Say why.", [])
    git(source.root, "commit", "-qam", "Track")
    target = tab.control("adopt")
    read = {"action": "adoption", "target": target, "task": other.id}
    seen = tab.ask("launch", **read)["seen"]
    begin = {**read, "action": "adopt", "seen": seen}
    waiting = tab.ask("launch", **begin)["job"]
    start = tab.ask("launch", action="start", target=tab.task("42")["target"])["job"]
    config = source.root / ".wade.yml"
    # Only this checkout has the filter. The base does not know it yet.
    config.write_text(config.read_text() + f"\nexclude: {{tasks: ['{other.id}', '42']}}\n")
    refused = tab.ask("launch", **read)
    assert "excluded" in refused["problem"] and "Private" not in str(refused)
    assert "excluded" in tab.ask("launch", **begin)["message"]
    # Both actions were ready before the filter. Neither asks for approval now.
    common = personal.by_alias("client").common_dir
    for job in (waiting, start):
        tab.run(job)
        assert "excluded" in jobs.load(common, job).message
    assert not records.history(common)


def test_an_excluded_file_never_leaves_an_existing_checkout(source: Host, tab: Tab) -> None:
    target = tab.control("adopt")
    read = {"action": "adoption", "target": target, "task": "42"}
    seen = tab.ask("launch", **read)["seen"]
    waiting = tab.ask("launch", **read | {"action": "adopt", "seen": seen})["job"]
    config = source.root / ".wade.yml"
    config.write_text(config.read_text() + "\nexclude: {paths: ['fix.py']}\n")
    refused = tab.ask("launch", **read)
    assert "excluded paths" in refused["message"] and "fix.py" not in str(refused)
    tab.run(waiting)
    common = personal.by_alias("client").common_dir
    assert "excluded" in jobs.load(common, waiting).message and not records.history(common)


def test_one_checkout_becomes_one_delivery(source: Host, tab: Tab) -> None:
    other = tracker(source).create_task("Explain retries", "Say why.", [])
    git(source.root, "commit", "-qam", "Track")
    target = tab.control("adopt")

    def begin(task: str, **choice: Any) -> dict[str, Any]:
        read = {"action": "adoption", "target": target, "task": task}
        seen = tab.ask("launch", **read)["seen"]
        return tab.ask("launch", **read | {"action": "adopt", "seen": seen, "choice": choice})

    first = begin("42")["job"]
    assert begin("42")["job"] == first
    for refused in (
        begin(other.id),  # The same changes for another task.
        begin("42", recipe="quick-fix"),
        # The question on screen would be about the existing work, not a new start.
        tab.ask("launch", action="start", target=tab.task("42")["target"]),
    ):
        assert "Finish it first" in refused["message"], refused


def test_server_side_selections_stay_bounded(tab: Tab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cockpit_targets, "_KEEP", 1)
    first = tab.task("42")["target"]
    assert first
    tab.page.server.offered.add(
        tab.page.server.offered._tasks[first].model_copy(update={"subject": "Another"})
    )
    assert "Refresh" in tab.ask("launch", action="options", target=first)["message"]
    invoke("status")

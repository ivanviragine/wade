"""Plan, edit and publish from the page. The actions run here, where the fixtures apply."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from tests.integration import test_jobs
from tests.integration.test_delivery import Host, invoke, response
from tests.integration.test_plan_publication import tracker
from tests.integration.test_planning import BLOCK, CLEAN, PLAN, file, saved
from wade.models.plan_bundle import BUNDLE_MARKER
from wade.models.task import Task
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import approval, job_worker, jobs, personal
from wade.services.delivery import plan_publication
from wade.ui import prompts

host = test_jobs.host
page = test_jobs.page
COPY = PLAN.replace("Bound retries", "Explain retries").replace("medium", "easy")
PAIR = (
    BUNDLE_MARKER
    + "\n```json\n"
    + json.dumps(
        {
            "plans": [
                {"filename": "PLAN-cap.md", "markdown": PLAN, "depends_on": ["PLAN-copy.md"]},
                {"filename": "PLAN-copy.md", "markdown": COPY},
            ]
        }
    )
    + "\n```\n"
)


class Plans:
    """One tab. Each action answers its questions in order and keeps what it showed."""

    def __init__(self, tab: httpx.Client, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tab = tab
        self.patch = monkeypatch
        self.asked: list[tuple[str, dict[str, str]]] = []

    def ask(self, action: str, **values: Any) -> dict[str, Any]:
        project = {} if action == "list" else {"project": "client"}
        reply = self.tab.post("/api/plans", json={"action": action, **project, **values})
        assert reply.status_code in (200, 400), reply.text
        body: dict[str, Any] = reply.json()
        return body

    def launch(self, action: str, **values: Any) -> dict[str, Any]:
        reply = self.tab.post("/api/launch", json={"action": action, **values})
        assert reply.status_code in (200, 400), reply.text
        body: dict[str, Any] = reply.json()
        return body

    def act(self, action: str, *answers: bool, **values: Any) -> dict[str, Any]:
        started = self.ask(action, **values)
        assert started.get("job"), started
        replies = iter(answers)
        self.asked = []

        def confirm(question: str, default: bool = False) -> bool:
            job = jobs.current()
            assert job
            self.asked.append((question, {fact.label: fact.value for fact in job.facts}))
            return next(replies)

        common = personal.by_alias("client").common_dir
        with self.patch.context() as fake:
            fake.setattr(prompts, "confirm", confirm)
            job_worker.main(str(common), started["job"])
        assert len(self.asked) == len(answers), self.asked
        [view] = [
            job
            for job in self.tab.post("/api/jobs", json={"open": [started["job"]]}).json()["jobs"]
            if job["id"] == started["job"]
        ]
        return view

    def read(self) -> dict[str, Any]:
        [row] = self.ask("list")["plans"]
        return self.ask("read", plan=row["id"])

    def control(self) -> str:
        cards = self.tab.post("/api/today").raise_for_status().json()["cards"]
        [found] = [
            c["id"]
            for card in cards
            if card["work"]["task"] and card["work"]["task"]["key"]["task_id"] == "42"
            for c in card["controls"]
            if c["kind"] == "plan"
        ]
        return str(found)


@pytest.fixture
def plans(page: test_jobs.Page, monkeypatch: pytest.MonkeyPatch) -> Iterator[Plans]:
    monkeypatch.setattr(approval, "under_agent", lambda: False)
    monkeypatch.setattr(job_worker, "under_agent", lambda: False)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    page.tab.post("/api/today").raise_for_status()
    yield Plans(page.tab, monkeypatch)


def change(plan: dict[str, Any]) -> dict[str, Any]:
    return {"plan": plan["id"], "updated": plan["updated"]}


def members(plan: dict[str, Any], edit: Callable[[str], str] = str) -> list[dict[str, Any]]:
    return [{"filename": t["filename"], "markdown": edit(t["markdown"])} for t in plan["tasks"]]


def test_a_brief_becomes_tasks_and_then_a_delivery(host: Host, plans: Plans) -> None:
    form = plans.ask("form")
    assert form["base"] == "integration" and form["recipe"] and not form["task"]
    assert "pr-only" not in {recipe["name"] for recipe in form["recipes"]}
    assert "Describe what" in plans.ask("start")["message"]
    before = len(tracker(host).list_tasks())
    done = plans.act(
        "start", True, False, brief="Safer retries\nEverywhere", text=PAIR, publish=True
    )
    assert done["state"] == "stopped" and "stays on this computer" in done["message"]
    assert done["subject"] == "Safer retries" and done["plan"] == saved(host).id
    (_, first), (question, offer) = plans.asked
    assert "integration at" in first["Target"] and "Create 2 tasks" in question
    assert "Bound retries" in "".join(offer.values())
    assert len(tracker(host).list_tasks()) == before

    plan = plans.read()
    assert plan["state"] == "ready" and plan["offers"] == ["publish", "revise"]
    assert not any(task["target"] for task in plan["tasks"])
    done = plans.act("publish", True, **change(plan))
    assert done["state"] == "done" and "Tasks created" in done["message"]
    assert host.review.call_count == 1  # Publishing never repeats the review.
    plan = plans.read()
    cap, copy = plan["tasks"]
    assert plan["state"] == "published" and not plan["offers"]
    assert cap["after"] == [copy["task"]] and cap["target"] and copy["target"]
    assert "past that step" in plans.ask("publish", **change(plan))["message"]
    begun = plans.launch("start", target=copy["target"])
    [job] = [
        j for j in jobs.history([personal.by_alias("client").common_dir]) if j.id == begun["job"]
    ]
    assert job.request.kind == "start" and copy["task"] in job.subject


def test_edit_a_blocked_plan_and_reject_an_older_version(host: Host, plans: Plans) -> None:
    host.review.return_value = response(BLOCK)
    control = plans.control()
    assert "#42" not in (task := plans.ask("form", task=control)["task"]) and "42" in task
    done = plans.act("start", True, task=control, text=PLAN)
    assert done["state"] == "done" and "rollback" in done["message"]
    plan = plans.read()
    assert plan["state"] == "blocked" and plan["offers"] == ["continue", "revise"]
    same = plans.ask("revise", **change(plan), members=members(plan))
    assert "Nothing changed" in same["message"]
    broken = plans.ask("revise", **change(plan), members=members(plan, lambda text: "No title"))
    assert "exactly one # Title" in broken["message"]
    other = plans.ask(
        "revise", **change(plan), members=[{"filename": "PLAN-x.md", "markdown": "x"}]
    )
    assert "This plan changed" in other["message"]

    host.review.return_value = response(CLEAN)
    edited = members(plan, lambda text: text.replace("a regression test", "a rollback"))
    edited[0]["complexity"] = "complex"
    # The first approval covered this plan's reviewers, as with `wade plan --resume --from`.
    done = plans.act("revise", **change(plan), members=edited, note="Added one.")
    assert done["state"] == "done" and "reviewed" in done["message"].lower()
    late = plans.ask("revise", **change(plan), members=members(plan), note="Second tab")
    assert "This plan changed" in late["message"]
    plan = plans.read()
    [only] = plan["tasks"]
    assert "a rollback" in only["markdown"] and only["complexity"] == "complex"
    assert plan["note"] == "Added one." and len(plan["history"]) == 2
    # An existing task needs no publication. Its implementation can start at once.
    assert plan["state"] == "ready" and only["target"] and only["task"]


def test_an_interrupted_publication_only_adds_what_is_missing(
    host: Host, plans: Plans, monkeypatch: pytest.MonkeyPatch
) -> None:
    create = MarkdownIssueProvider.create_planned
    created: list[str] = []

    def lose_reply(self: MarkdownIssueProvider, *args: object, **kwargs: object) -> Task:
        result = create(self, *args, **kwargs)
        created.append(result.id)
        if len(created) == 1:
            raise OSError("lost response")
        return result

    monkeypatch.setattr(MarkdownIssueProvider, "create_planned", lose_reply)
    failed = plans.act("start", True, True, brief="Safer retries", text=PAIR, publish=True)
    assert failed["state"] == "failed" and len(created) == 1
    plan = plans.read()
    assert plan["state"] == "publishing" and plan["offers"] == ["publish"]
    assert not any(task["target"] for task in plan["tasks"])
    refused = plans.ask("revise", **change(plan), members=members(plan), note="Too late")
    assert "past that step" in refused["message"]
    # The approved offer continues without asking for the same tasks twice.
    done = plans.act("publish", **change(plan))
    assert done["state"] == "done" and len(created) == 2
    assert all(task["target"] for task in plans.read()["tasks"])


def test_a_large_plan_stays_out_of_the_record_and_its_text_is_checked(
    host: Host, plans: Plans
) -> None:
    long = PLAN + "\n## Notes\n" + "A detail.\n" * 24_000
    names = [f"PLAN-part{i}.md" for i in range(6)]
    parts = [{"filename": n, "markdown": long.replace("Bound", n[5:10])} for n in names]
    text = f"{BUNDLE_MARKER}\n```json\n{json.dumps({'plans': parts})}\n```\n"
    assert len(text) > 1024 * 1024
    started = plans.ask("start", brief="Large", text=text)
    common = personal.by_alias("client").common_dir
    job = jobs.load(common, started["job"])
    assert len(job.model_dump_json()) < 10_000
    [material] = (common / ".wade").rglob(f"{job.id}-material.json")
    material.write_bytes(material.read_bytes().replace(b"A detail", b"A DETAIL", 1))
    job_worker.main(str(common), job.id)
    assert jobs.load(common, job.id).state == "failed" and not host.review.called
    assert plans.act("start", True, brief="Large", text=text)["state"] == "done"
    assert len(plans.read()["tasks"]) == 6


def test_exclusions_hide_the_whole_plan_and_its_action(host: Host, plans: Plans) -> None:
    done = plans.act("start", True, True, brief="Safer retries", text=PAIR, publish=True)
    plan = plans.read()
    child = plan["tasks"][0]["task"].lstrip("#")
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + f"\nexclude: {{tasks: ['{child}']}}\n")
    assert not plans.ask("list")["plans"]
    assert "excluded" in plans.ask("read", plan=plan["id"])["message"]
    # An exclusion also stops a page that still shows the task.
    refused = plans.launch("start", target=plan["tasks"][0]["target"])
    assert "excluded" in refused["message"] and not refused["job"]
    listed = plans.tab.post("/api/jobs", json={"open": [done["id"]]}).json()["jobs"]
    assert [job["subject"] for job in listed] == ["Excluded work"]


def test_a_cli_permission_never_skips_the_page_approval(host: Host, plans: Plans) -> None:
    host.prompt.return_value = True
    with plans.patch.context() as terminal:
        terminal.setattr(approval, "confirm_action", host.prompt)
        terminal.setattr(plan_publication, "publish", lambda *args, **kwargs: False)
        invoke("plan", "Try", "--from", file(host), "--publish-up-to", "1")
    assert saved(host).permission and not saved(host).publication
    done = plans.act("publish", False, **change(plans.read()))
    assert done["state"] == "stopped" and "Create 1 tasks" in plans.asked[0][0]
    assert len(tracker(host).list_tasks()) == 2


def test_an_edit_waits_for_the_action_on_the_same_plan(host: Host, plans: Plans) -> None:
    host.review.return_value = response(BLOCK)
    plans.act("start", True, brief="Safer retries", text=PLAN)
    plan = plans.read()
    running = plans.ask("continue", **change(plan))["job"]
    assert plans.ask("continue", **change(plan))["job"] == running
    edited = members(plan, lambda text: text + "\n## Rollback\nRevert it.\n")
    busy = plans.ask("revise", **change(plan), members=edited)
    assert "Your text is kept" in busy["message"]
    # Another plan is separate work.
    assert plans.ask("start", brief="Something else", text=PLAN)["job"] != running


def test_an_offline_page_only_reads_plans(host: Host, plans: Plans, page: test_jobs.Page) -> None:
    plans.act("start", True, brief="Safer retries", text=PLAN)
    plan = plans.read()
    page.server.offline, page.server.launches = True, False
    assert plans.read()["tasks"] == plan["tasks"]
    assert "online" in plans.ask("form")["message"]
    assert "online" in plans.ask("publish", **change(plan))["message"]
    # Without a terminal behind the server, the same request becomes a command.
    page.server.offline = False
    shown = plans.ask("publish", **change(plan))
    assert f"wade plan --publish --resume {plan['id']}" in shown["command"] and not shown["job"]

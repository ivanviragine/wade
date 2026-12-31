"""Plan, edit and publish from the page. The actions run here, where the fixtures apply."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.integration import test_jobs
from tests.integration.delivery_project import fake_writer, git
from tests.integration.test_delivery import Host, invoke, response
from tests.integration.test_plan_publication import tracker
from tests.integration.test_planning import BLOCK, CLEAN, PLAN, file, saved
from wade.models.activity import Exclusions
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import TaskKey
from wade.models.plan_bundle import BUNDLE_MARKER
from wade.models.task import Task
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import approval, job_views, job_worker, jobs, personal, repo_groups
from wade.services.delivery import plan_publication, records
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
        body = {"action": action, **({} if action == "list" else {"project": "client"})}
        if action != "list":
            body["mark"] = repo_groups.mark([personal.by_alias("client")])
        reply = self.tab.post("/api/plans", json=body | values)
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

        def confirm(question: str, default: bool = False, details: str = "") -> bool:
            job = jobs.current()
            assert job
            asked = f"{question}\n{details}".strip()  # The page shows both.
            self.asked.append((asked, {fact.label: fact.value for fact in job.facts}))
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
    plans.control()  # Another tab refreshes. This one keeps its button.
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
    # Another tab can add a draft PR to this plan. An old button must not promote it.
    records.save(saved(host))
    old = plans.launch("start", target=only["target"], choice={"use_brief": True})
    assert "This plan changed" in old["message"]
    [only] = plans.read()["tasks"]
    begun = plans.launch("start", target=only["target"])["job"]
    # A newer plan for the same task arrives before that action starts.
    with plans.patch.context() as terminal:
        terminal.setattr(approval, "confirm_action", host.prompt)
        invoke("plan", "--issue", "42", "--from", file(host))
    common = personal.by_alias("client").common_dir
    job_worker.main(str(common), begun)
    job = jobs.load(common, begun)
    assert job.state == "failed" and "newer" in job.message and not job.run_id


def test_a_new_plan_keeps_the_base_of_the_work_it_replaces(
    host: Host, plans: Plans, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(host.root, "push", "origin", "HEAD:refs/heads/release")
    fake_writer(host.root, monkeypatch, "exit 0\n")
    with plans.patch.context() as terminal:
        terminal.setattr(approval, "confirm_action", host.prompt)
        invoke("implement", "42", "--base", "release")
    control = plans.control()
    assert plans.ask("form", task=control)["base"] == "release"
    plans.act("start", True, task=control, text=PLAN)
    assert plans.read()["base"] == saved(host).target.base == "release"


def test_a_late_refusal_says_that_the_text_was_not_used(host: Host, plans: Plans) -> None:
    plans.act("start", True, brief="Safer retries", text=PLAN)
    plan = plans.read()
    edited = members(plan, lambda text: text + "\n## Rollback\nRevert it.\n")
    started = plans.ask("revise", **change(plan), members=edited)["job"]
    with plans.patch.context() as terminal:
        terminal.setattr(approval, "confirm_action", host.prompt)
        invoke("plan", "--resume", plan["id"], "--from", file(host, PLAN + "\nIn a terminal.\n"))
    common = personal.by_alias("client").common_dir
    job_worker.main(str(common), started)
    [view] = [
        job
        for job in plans.tab.post("/api/jobs", json={"open": [started]}).json()["jobs"]
        if job["id"] == started
    ]
    assert view["state"] == "failed" and "This plan changed" in view["message"]
    assert view["plan"] == plan["id"] and not view["applied"]

    # An action can also own the plan, and save it, before it refuses to go on.
    plan = plans.read()
    edited = members(plan, lambda text: text + "\n## Rollback\nRevert it.\n")
    (Path(plan["checkout"]) / "stray.py").write_text("change\n")
    failed = plans.act("revise", **change(plan), members=edited)
    assert failed["state"] == "failed" and not failed["applied"]
    kept = plans.read()
    assert kept["updated"] != plan["updated"] and "Rollback" not in kept["tasks"][0]["markdown"]
    (Path(plan["checkout"]) / "stray.py").unlink()
    done = plans.act("revise", True, **change(kept), members=edited)
    assert done["applied"] and "Rollback" in plans.read()["tasks"][0]["markdown"]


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


def test_an_exclusion_stops_a_planner_that_has_not_started(host: Host, plans: Plans) -> None:
    started = plans.ask("start", task=plans.control(), text=PLAN)["job"]
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + "\nexclude: {tasks: ['42']}\n")  # Not committed.
    common = personal.by_alias("client").common_dir
    job_worker.main(str(common), started)
    job = jobs.load(common, started)
    assert job.state == "failed" and "excluded" in job.message
    assert not records.plans(common)


def test_exclusions_hide_the_whole_plan_and_its_action(host: Host, plans: Plans) -> None:
    early = plans.act("start", True, brief="Safer retries", text=PAIR)
    done = plans.act("publish", True, **change(plans.read()))
    plan = plans.read()
    child = plan["tasks"][0]["task"].lstrip("#")
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + f"\nexclude: {{tasks: ['{child}']}}\n")
    assert not plans.ask("list")["plans"]
    assert "excluded" in plans.ask("read", plan=plan["id"])["message"]
    # A page that stayed open can still offer the other task of this plan.
    for task in plan["tasks"]:
        assert "excluded" in plans.launch("start", target=task["target"])["message"]
    # An exclusion also stops a page that still shows the task.
    refused = plans.launch("start", target=plan["tasks"][0]["target"])
    assert "excluded" in refused["message"] and not refused["job"]
    # The first action ended, and was read, before these tasks existed.
    opened = {"open": [early["id"], done["id"]]}
    listed = plans.tab.post("/api/jobs", json=opened).json()["jobs"]
    assert [job["subject"] for job in listed] == ["Excluded work"] * 2


def test_the_current_project_sets_exclusions_for_all_child_bases(
    host: Host, plans: Plans, page: test_jobs.Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job_views, "_FRESH", 0.001)
    git(host.root, "push", "origin", "HEAD:refs/heads/release")
    text = PLAN + "\n## Base Branch\n\nrelease\n"
    done = plans.act("start", True, True, brief="Safer retries", text=text, publish=True)
    plan = plans.read()
    assert page.job(done["id"])["subject"] == "Safer retries"
    child = plan["tasks"][0]["task"].lstrip("#")
    assert plan["base"] == "integration" and plan["tasks"][0]["base"] == "release"
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + f"\nexclude: {{tasks: ['{child}']}}\n")
    git(host.root, "commit", "-qam", "Exclude")
    git(host.root, "push", "origin", "HEAD:refs/heads/release")
    git(host.root, "reset", "-q", "--hard", "HEAD~1")
    git(host.root, "fetch", "-q", "origin")
    # A remote release branch does not override the checkout's project preferences.
    assert plans.ask("list")["plans"]
    config.write_text(config.read_text() + f"\nexclude: {{tasks: ['{child}']}}\n")
    assert not plans.ask("list")["plans"]
    assert page.job(done["id"])["subject"] == "Excluded work"
    page.server.offline = True
    assert "excluded" in plans.ask("read", plan=plan["id"])["message"]


def test_clickup_children_follow_the_list_filter_in_every_view(
    host: Host, plans: Plans, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = plans.act("start", True, True, brief="Safer retries", text=PLAN, publish=True)
    plan = saved(host)
    assert plan.publication
    [name] = plan.publication.created
    # As published to ClickUp, before a filter names the list it went to.
    key = TaskKey(provider=ProviderID.CLICKUP, scope="team", task_id="001Ab/z")
    plan.publication.created[name] = key
    plan.accepted = {name: plan.accepted[name].model_copy(update={"task": key})}
    provider = ProviderConfig(name=ProviderID.CLICKUP, settings={"team_id": "t", "list_id": "pay"})
    config = plan.target.config.model_copy(update={"provider": provider})
    plan.target = plan.target.model_copy(update={"config": config})
    records.save(plan)

    def shown(*lists: str) -> str:
        rules = Exclusions(lists=lists)
        with monkeypatch.context() as filters:
            filters.setattr(personal, "exclusions", lambda _: rules)
            opened = {"open": [done["id"]]}
            [job] = plans.tab.post("/api/jobs", json=opened).json()["jobs"]
        return str(job["subject"])

    assert shown() == shown("other") == "Safer retries"
    assert shown("pay") == "Excluded work"


def test_a_cli_permission_never_skips_the_page_approval(
    host: Host, plans: Plans, page: test_jobs.Page
) -> None:
    host.prompt.return_value = True
    with plans.patch.context() as terminal:
        terminal.setattr(approval, "confirm_action", host.prompt)
        terminal.setattr(plan_publication, "publish", lambda *args, **kwargs: False)
        invoke("plan", "Try", "--from", file(host), "--publish-up-to", "1")
    assert saved(host).permission and not saved(host).publication
    plan = plans.read()
    page.server.launches = False
    shown = plans.ask("publish", **change(plan))
    assert "may not ask again" in shown["message"] and shown["command"]
    page.server.launches = True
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


def test_one_approval_covers_one_publication(host: Host, plans: Plans) -> None:
    plans.act("start", True, brief="Safer retries", text=PLAN)
    plan = plans.read()
    running = plans.ask("publish", **change(plan))["job"]
    assert plans.ask("publish", **change(plan))["job"] == running
    assert "Finish it first" in plans.ask("publish", **change(plan), drafts=True)["message"]


def test_a_request_that_cannot_be_saved_leaves_nothing(
    host: Host, plans: Plans, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "_MATERIAL", 10)
    assert "Cannot save" in plans.ask("start", brief="Private", text=PLAN)["message"]
    common = personal.by_alias("client").common_dir
    assert not jobs.history([common])
    assert not list((common / ".wade/delivery").rglob("*-material.json"))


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
    # A command cannot carry a bundle and the note to its reviewers.
    edited = members(plan, lambda text: text + "\n## Rollback\nRevert it.\n")
    refused = plans.ask("revise", **change(plan), members=edited, note="Added")
    assert "your own terminal" in refused["message"] and not refused.get("command")

"""Projects on the page: exact scopes, and changes that keep what the form cannot see."""

from __future__ import annotations

import json
import shlex
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from crossby import api
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID

from tests.integration import test_ask_chat, test_cockpit_settings, test_daily, test_repo_groups
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_cockpit_settings import Answer
from tests.integration.test_daily import cli
from wade.models.activity import Evidence, Location, Registration
from wade.models.brief import Visit, Visits
from wade.models.cockpit import Control, Operation, StandupRequest
from wade.models.cockpit_ask import AskOperation
from wade.models.cockpit_launch import Adoption
from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.daily import Coverage, Daily, DeliveryFact, LocalWork, Part, TaskFact, Work
from wade.models.job import Job, JobRequest
from wade.models.launch import ExistingWork
from wade.models.repo_groups import Groups, Scope
from wade.services import (
    ask,
    briefing,
    cockpit,
    cockpit_actions,
    cockpit_launch,
    continuity,
    daily,
    daily_sources,
    daily_views,
    job_views,
    job_worker,
    jobs,
    personal,
    registration,
    repo_groups,
    task_status,
    visits,
)
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import terminal

project = test_daily.project
repos = test_repo_groups.repos
finish = test_cockpit_settings.finish


def send(tab: httpx.Client, route: str, **body: object) -> httpx.Response:
    # A standup asks Git about every repository, which takes a while on a busy computer.
    return tab.post(f"/api/{route}", json=body, timeout=30)


def test_the_page_groups_repositories_without_losing_one_it_cannot_see(
    repos: dict[str, Path],
) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        shown = send(tab, "today").json()["projects"]
        assert shown["projects"] == [] and set(shown["ungrouped"]) == {"api", "web", "shared"}
        mark = shown["registered"]
        assert send(tab, "projects", action="save", name="Payments", add=["api"]).status_code == 400
        made = send(
            tab, "projects", action="save", name="Payments", add=["api", "web"], registered=mark
        ).json()
        [first] = made["projects"]
        assert made["saved"] == first["id"] and made["ungrouped"] == ["shared"]
        # Another folder that WADE does not know right now stays a member.
        group = repo_groups.find("Payments")
        file = test_repo_groups.saved()
        file.write_text(
            Groups(
                projects=(
                    group.model_copy(
                        update={"repositories": (*group.repositories, Path("/elsewhere"))}
                    ),
                )
            ).model_dump_json()
        )
        change = {"id": first["id"], "name": "Checkout", "color": "rose"}
        saved = send(
            tab,
            "projects",
            action="save",
            **change,
            add=["shared"],
            remove=["api"],
            registered=mark,
        ).json()
        [now] = saved["projects"]
        assert now.pop("mark") and now == {**change, "repositories": ["web", "shared"]}
        assert Path("/elsewhere") in repo_groups.find("Checkout").repositories
        # What the form did not touch stays as another tab or a terminal left it.
        repo_groups.recolor("Checkout", "teal")
        kept = send(
            tab, "projects", action="save", id=first["id"], add=["api"], registered=mark
        ).json()
        [now] = kept["projects"]
        assert (now["name"], now["color"]) == ("Checkout", "teal") and "api" in now["repositories"]
        send(tab, "projects", action="save", id=first["id"], remove=["api"], registered=mark)
        # Another repository can have a name from the form by now.
        stale = {"registered": "0" * 8, "add": ["api"]}
        refused = send(tab, "projects", action="save", id=first["id"], **stale)
        assert refused.status_code == 400 and "have changed" in refused.json()["message"]
        fresh = {"registered": kept["registered"], "add": []}
        assert send(tab, "projects", action="save", id=first["id"], **fresh).status_code == 200
        # A saved reading carries the projects as they are now.
        cli("project", "rename", "Checkout", "Shop")
        glance = send(tab, "today", saved=True).json()
        assert glance["saved"] and glance["projects"]["projects"][0]["name"] == "Shop"
        for wrong in (
            {"action": "save", "name": "none"},
            {"action": "save", "name": "New", "add": ["absent"]},
            {"action": "save", "id": "0" * 12, "name": "New"},
            {"action": "save", "id": "none", "name": "New"},
            {"action": "delete", "id": "0" * 12},
        ):
            refused = send(tab, "projects", **wrong)
            assert refused.status_code == 400 and refused.json()["message"]
        assert not send(tab, "projects", action="delete", id=first["id"]).json()["projects"]
        # A damaged file leaves the rest of the page as it is.
        file.write_text("[]")
        broken = send(tab, "today").json()
        assert "preserved" in broken["projects"]["problem"] and broken["cards"]
    with CockpitServer("api", offline=False, quota=None) as ui, browser(ui) as tab:
        assert send(tab, "today").json()["projects"] is None
        assert send(tab, "projects", action="save", name="Mine").status_code == 400
        assert send(tab, "standup", group="none").status_code == 400
        assert send(tab, "standup", project="web").status_code == 400


def test_marked_ask_selections_resolve_for_other_commands(repos: dict[str, Path]) -> None:
    cli("project", "create", "Payments", "api")
    project = personal.by_alias("api")
    reference = repo_groups.bound_repository(project).repo
    assert reference is not None
    for selection in (reference, f"api@{repo_groups.bound('Payments')}"):
        assert continuity.resume_target(selection) == (project.root, False)
        assert task_status._project(selection) == project
    cli("project", "remove", "Payments", "api")
    with pytest.raises(continuity.ContinuityError, match="changed"):
        continuity.resume_target(selection)
    with pytest.raises(personal.PersonalError, match="changed"):
        task_status._project(selection)


def test_the_cockpit_uses_a_separate_option_for_project_scope(repos: dict[str, Path]) -> None:
    cli("project", "create", "Payments", "api", "web")
    target = "api@" + repo_groups.bound("Payments")
    result = cli("ui", "--repo", target, "--no-open", ok=False)
    assert "Use --project for a project" in result


def test_a_fixed_cockpit_refuses_a_replacement_checkout(repos: dict[str, Path]) -> None:
    with CockpitServer("api", offline=True, quota=None) as ui, browser(ui) as tab:
        send(tab, "today").raise_for_status()
        cli("repo", "remove", "api")
        cli("repo", "remove", "web")
        cli("repo", "add", str(repos["web"]), "--as", "api")
        rejected = send(tab, "today")
        assert rejected.status_code == 400
        assert "another repository" in rejected.json()["message"]


def test_standup_resolves_the_current_checkout_alias(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(repos["api"])
    with CockpitServer(".", offline=True, quota=None) as ui, browser(ui) as tab:
        shown = send(tab, "today").raise_for_status().json()
        report = send(tab, "standup").raise_for_status().json()
        assert report["today"] == shown["standup"]["observed"]
        assert send(tab, "standup", project="web").status_code == 400


def test_standup_rejects_a_historical_read_from_another_checkout(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = cockpit.overview("api", offline=True, quota=None)
    collect = daily.collect

    def old_days(scope: Scope | str | None = None, **options: Any) -> Daily:
        reading = collect(scope, **options)
        return reading.model_copy(update={"marks": {"api": "a different checkout"}})

    monkeypatch.setattr(daily, "collect", old_days)
    with pytest.raises(personal.PersonalError, match="Repository changed"):
        cockpit.standup(view, "api", StandupRequest())


def test_an_identical_task_keeps_its_action_in_each_repository(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    task = TaskFact(
        key=TaskKey(provider="clickup", scope="team/list", task_id="task"),
        title="Prepare an estimate",
        status="open",
        closed=False,
        observed_at=now,
    )
    work = Work(
        project="api",
        task=task,
        also=("web",),
        listed=("web",),
        parts={name: Part(lists=True) for name in ("api", "web")},
    )
    assert not work.split()
    reading = Daily(
        date=now.date(),
        work=(work,),
        attention=daily_views.actions((work,), now.date()),
        coverage=(),
    )
    monkeypatch.setattr(daily, "collect", lambda *_args, **_options: reading)
    [card] = cockpit.overview(None, offline=True, quota=None).cards
    assert card.action and card.action.project == "api"
    share = card.shares["web"]
    assert share.action and share.action.project == "web"
    assert share.group == card.group == "todo"


def test_work_that_repositories_share_shows_in_each_of_them(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first one to list a task must not hide it from a project with only the second."""
    test_daily.git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    second = project.parent / "second"
    test_daily.git("clone", "-q", str(project), str(second))
    test_daily.git("-C", str(second), "remote", "set-url", "origin", "https://github.com/acme/two")
    tracker = ("--provider", "clickup", "--team-id", "workspace", "--list-id", "list")
    token = ("--token-env", "CLIENT_CLICKUP")
    cli("repo", "add", str(second), "--as", "second", *tracker, *token)
    cli("project", "create", "Apps", "second")
    test_daily.github(monkeypatch, [test_daily.pull(viewerDidAuthor=False, headRefName="other")])
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        cards = send(tab, "today").json()["cards"]
        [card] = [c for c in cards if c["work"]["task"]]
        assert (card["work"]["project"], card["work"]["also"]) == ("client", ["second"])
        starts = [(c["project"], c["label"]) for c in card["controls"] if c["kind"] == "start"]
        assert starts == [("client", "Start in client"), ("second", "Start in second")]
        assert ui.view
        [work] = [c.work for c in ui.view.cards if c.work.task]
        assert set(work.registrations) == {"client", "second"}
        delivery = DeliveryFact(
            run_id="owner-run",
            recipe="default",
            phase="parked",
            base="main",
            destination_branch="work",
            head=None,
            pr=None,
            started=True,
            checked_at=None,
            passed=None,
            delivered=None,
            covers_task=True,
        )
        owner = work.registrations["client"]
        saved = LocalWork(
            project=owner.alias,
            location=Location(common_dir=owner.common_dir, path=owner.root, branch="work"),
            delivery=delivery,
        )
        parked = work.model_copy(update={"local": [saved]})
        offered = cockpit_actions.controls(parked, offline=False)
        assert [c.project for c in offered if c.kind == "start"] == ["second"]
        assert [(c.project, c.row) for c in offered if c.kind == "plan"] == [
            ("second", None),
            ("client", 0),
        ]
        # A shared PR shows it there as well. Only its own tracker can start it.
        same = work.model_copy(update={"listed": ()})
        kinds = {(c.project, c.kind) for c in cockpit_actions.controls(same, offline=False)}
        assert ("client", "start") in kinds and not any(name == "second" for name, _ in kinds)
        # The PR is taken over where it is, not where its task is only listed.
        [pr] = [p for c in ui.view.cards for p in c.work.pulls]
        pr = pr.model_copy(update={"author": True})
        parts = {"second": Part(lists=True), "client": Part(holds=True, pulls=(pr.url,))}
        moved = {"project": "second", "also": ("client",), "pulls": [pr], "parts": parts}
        offered = cockpit_actions.controls(work.model_copy(update=moved), offline=False)
        assert [c.project for c in offered if c.kind == "adopt"] == ["client"]
        # Each repository can adopt its own PR from a shared task.
        second_url = "https://github.com/acme/two/pull/12"
        second_pull = pr.model_copy(
            update={
                "key": pr.key.model_copy(
                    update={"number": 12, "repository": "github.com/acme/two"}
                ),
                "url": second_url,
            }
        )
        two_pulls = {
            "project": "client",
            "pulls": [pr, second_pull],
            "parts": {
                "client": Part(lists=True, holds=True, pulls=(pr.url,)),
                "second": Part(lists=True, holds=True, pulls=(second_url,)),
            },
        }
        seen = work.model_copy(update=two_pulls)
        adopts = [c for c in cockpit_actions.controls(seen, offline=False) if c.kind == "adopt"]
        assert [c.project for c in adopts] == ["client", "second"]
        control = adopts[1]
        found = cockpit_launch._source(
            Operation(control=control, work=seen, task_id=None),
            Adoption(target=control.id, task=None, title=None),
        )
        assert (found.path, found.pr) == (second, 12)
        # A merge has its number only for those who have that PR.
        now = datetime.now(UTC)
        merged = pr.model_copy(update={"merged_at": now})
        [task] = [c for c in ui.view.cards if c.work.task]
        for having, known in (("client", "second"), True), (("client",), False):
            news = {"unblocked": merged, "unblocked_in": having}
            todo = task.model_copy(
                update={"group": "todo", "work": work.model_copy(update=news), "action": None}
            )
            [tip] = briefing.tips([todo], [], frozenset(), now)
            [event] = briefing.events([todo], [], now - timedelta(hours=1), now)
            assert tip.projects == event.projects == ("client", "second")
            for text in (tip.text, event.text):
                assert (f"PR #{pr.key.number}" in text) is known, text
        assert work.task
        local_title = "Use the repository-specific title"
        observed = work.task.model_copy(update={"title": local_title})
        projected = work.model_copy(
            update={"parts": {**work.parts, "second": Part(lists=True, task=observed)}}
        )
        launch = Mock()
        monkeypatch.setattr(cockpit_actions, "request", Mock())
        monkeypatch.setattr(jobs, "launch", launch)
        choice = Control(kind="review", label="Review pull request", project="second")
        cockpit_actions.launch(Operation(control=choice, work=projected, task_id=None))
        assert local_title in launch.call_args.kwargs["subject"]
        assert work.task.title not in launch.call_args.kwargs["subject"]
    alone = test_daily.result("today", "--project", "Apps")
    assert [item["project"] for item in alone["attention"]] == ["second"]


def test_a_tracker_outage_keeps_only_the_repositorys_own_saved_link(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = test_daily.git
    git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    cli("link", "86Ab")
    test_daily.github(monkeypatch, [test_daily.pull(title="Shared PR")])
    refresh = daily_sources.refresh

    def read(facts: Any, source: Any, *args: Any, **kwargs: Any) -> Any:
        if source == "clickup":
            return None, Coverage(project=facts.project.alias, source=source, state="unavailable")
        return refresh(facts, source, *args, **kwargs)

    monkeypatch.setattr(daily_sources, "refresh", read)
    clone = project.parent / "other"
    git("clone", "-q", str(project), str(clone))
    git("-C", str(clone), "remote", "set-url", "origin", test_daily.ORIGIN)
    cli("repo", "add", str(clone), "--as", "observer")

    view = cockpit.overview(None, offline=False, quota=None)
    [card] = [card for card in view.cards if card.work.task and card.work.pulls]
    name = card.work.local[0].project
    assert card.work.parts[name].linked
    assert card.work.only(name).task and card.work.only(name).task.title == "Retry checkout"
    assert card.work.only("observer").task is None


def test_narrowing_shared_work_twice_keeps_the_right_commit(tmp_path: Path) -> None:
    commits = [
        Evidence(
            kind="commit",
            at=datetime.now(UTC),
            location=Location(
                common_dir=tmp_path / alias / ".git",
                path=tmp_path / alias,
                branch="main",
                head=str(number) * 40,
            ),
            source="git",
        )
        for number, alias in enumerate(("api", "web"), start=1)
    ]
    work = Work(
        project="api",
        also=("web",),
        commits=commits,
        parts={"api": Part(holds=True, commits=(0,)), "web": Part(holds=True, commits=(1,))},
    )
    narrowed = work.only("web")
    assert narrowed.only("web").commits == [commits[1]]
    assert narrowed.places == narrowed.readers == ("web",)
    assert set(narrowed.parts) == {"web"}


@pytest.mark.parametrize("damaged", [None, "record", "lock"])
def test_a_live_adoption_or_unreadable_launch_can_hold_a_shared_task(
    repos: dict[str, Path], damaged: str | None
) -> None:
    task = TaskKey(provider="github", scope="github.com/acme/work", task_id="7")
    adopter, other = (personal.by_alias(alias) for alias in ("api", "web"))
    active = Job(
        project=adopter.alias,
        label="Adopt",
        subject="Shared task",
        common=adopter.common_dir,
        request=JobRequest(kind="adopt", registration=adopter),
    )
    jobs.save(active)
    with jobs.owned(active.common, active.id):
        jobs.created(task, None)
        private = active.common / ".wade" / "delivery" / "jobs"
        if damaged == "record":
            (private / (active.id + ".json")).write_text("unreadable")
        if damaged == "lock":
            lock = private / (active.id + ".lock")
            lock.unlink()
            lock.symlink_to(private / (active.id + ".json"))
        request = JobRequest(kind="start", registration=other, task=task)
        message = {
            None: "Another repository",
            "record": "Cannot read this action",
            "lock": "Cannot verify who owns",
        }[damaged]
        with pytest.raises(jobs.JobError, match=message):
            jobs.launch(request, label="Start", subject=active.subject)
    assert not jobs.history([other.common_dir])


def test_an_adoption_cannot_take_a_task_that_another_checkout_started(
    repos: dict[str, Path],
) -> None:
    task = TaskKey(provider="github", scope="github.com/acme/work", task_id="7")
    adopter, other = (personal.by_alias(alias) for alias in ("api", "web"))
    starting = Job(
        project=other.alias,
        common=other.common_dir,
        request=JobRequest(kind="start", registration=other, task=task),
        label="Start",
        subject="Shared task",
    )
    jobs.save(starting)
    adoption = Job(
        project=adopter.alias,
        common=adopter.common_dir,
        request=JobRequest(kind="adopt", registration=adopter),
        label="Adopt",
        subject="Shared task",
    )
    jobs.save(adoption)
    with jobs.owned(adoption.common, adoption.id):
        with pytest.raises(jobs.JobError, match="Another action is already starting"):
            jobs.claim_adopted(task, None)
        assert jobs.load(adoption.common, adoption.id).created_task == task


def test_two_adoptions_cannot_claim_the_same_pull_request(repos: dict[str, Path]) -> None:
    pull = PullRequestKey(repository="github.com/acme/shared", number=7)
    first, second = (
        Job(
            project=repo.alias,
            common=repo.common_dir,
            request=JobRequest(kind="adopt", registration=repo),
            label="Adopt",
            subject="Shared work",
        )
        for repo in (personal.by_alias("api"), personal.by_alias("web"))
    )
    # A parked question in the first job retains its ownership lock.
    first.adopted_pull, first.state = pull, "waiting"
    jobs.save(first)
    jobs.save(second)
    with (
        jobs.safe_state.hold_state_file(first.common, jobs._JOBS, first.id + ".lock"),
        jobs.owned(second.common, second.id),
    ):
        with pytest.raises(jobs.JobError, match="already adopting this pull request"):
            jobs.claim_adopted_pull(pull)
        jobs.claim_adopted_pull(pull.model_copy(update={"number": 8}))
        assert jobs.load(second.common, second.id).adopted_pull != pull


def test_distinct_pull_requests_can_be_adopted_for_the_same_task(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    task = TaskKey(provider="github", scope="github.com/acme/work", task_id="7")
    api, web = (personal.by_alias(alias) for alias in ("api", "web"))

    def adopt(repo: Registration, number: int) -> JobRequest:
        pull = PullRequestKey(repository="github.com/acme/shared", number=number)
        return JobRequest(
            kind="adopt",
            registration=repo,
            task=task,
            source=ExistingWork(path=repo.root, pr=number, pull=pull),
        )

    def start(request: JobRequest, *, label: str, subject: str, **_: object) -> Job:
        repo = request.registration
        job = Job(
            project=repo.alias,
            common=repo.common_dir,
            label=label,
            subject=subject,
            request=request,
        )
        jobs.save(job)
        return job

    monkeypatch.setattr(jobs, "start", start)
    job = jobs.launch(adopt(api, 1), label="Adopt", subject="Shared task")
    resumed = JobRequest(kind="resume", registration=api, task=task, run_id="a" * 32)
    with pytest.raises(jobs.JobError, match="Another action"):
        jobs.launch(resumed, label="Resume", subject="Shared task")
    jobs.save(job.model_copy(update={"run_id": resumed.run_id}))
    assert jobs.launch(resumed, label="Resume", subject="Shared task").id == job.id
    other_run = "b" * 32
    question = jobs.launch(
        JobRequest(kind="ask", registration=api, run_id=other_run),
        label="Ask on GitHub",
        subject="Another delivery",
    )
    other_resume = JobRequest(kind="resume", registration=api, run_id=other_run)
    with pytest.raises(jobs.JobError, match="Another action"):
        jobs.launch(other_resume, label="Resume", subject="Another delivery")
    jobs.save(question.model_copy(update={"run_id": other_run}))
    with pytest.raises(jobs.JobError, match="Another action"):
        jobs.launch(other_resume, label="Resume", subject="Another delivery")
    original, attached = "c" * 32, "d" * 32
    update = jobs.launch(
        JobRequest(kind="update", registration=api, run_id=original),
        label="Update and recheck",
        subject="Updated delivery",
    )
    jobs.save(update.model_copy(update={"run_id": attached}))
    requested = JobRequest(kind="resume", registration=api, run_id=attached)
    assert jobs.launch(requested, label="Resume", subject="Updated delivery").id == update.id
    with pytest.raises(jobs.JobError, match="Another action"):
        jobs.launch(
            requested.model_copy(update={"run_id": original}), label="Resume", subject="Old"
        )
    with pytest.raises(jobs.JobError, match="Another action"):
        jobs.launch(adopt(api, 2), label="Adopt", subject="Shared task")
    with pytest.raises(jobs.JobError, match="Another repository"):
        jobs.launch(adopt(web, 1), label="Adopt", subject="Shared task")
    with pytest.raises(jobs.JobError, match="Another repository"):
        jobs.launch(
            JobRequest(kind="resume", registration=web, task=task, run_id="a" * 32),
            label="Resume",
            subject="Shared task",
        )
    assert jobs.launch(adopt(web, 2), label="Adopt", subject="Shared task").project == "web"


def test_two_checkouts_cannot_start_the_same_task_at_once(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    task = TaskKey(provider="github", scope="github.com/acme/work", task_id="7")
    first, second = (
        JobRequest(kind="start", registration=personal.by_alias(alias), task=task)
        for alias in ("api", "web")
    )

    def start(request: JobRequest, *, label: str, subject: str, **_: object) -> Job:
        action = Job(
            project=request.registration.alias,
            label=label,
            subject=subject,
            common=request.registration.common_dir,
            request=request,
        )
        jobs.save(action)
        return action

    monkeypatch.setattr(jobs, "start", start)
    active = jobs.launch(first, label="Start", subject="Shared task")
    assert jobs.launch(first, label="Start", subject="Shared task").id == active.id
    with pytest.raises(jobs.JobError, match="Another repository"):
        jobs.launch(second, label="Start", subject="Shared task")
    assert not jobs.history([second.registration.common_dir])

    active.created -= jobs._STARTING
    jobs.save(active)
    assert jobs.launch(second, label="Start", subject="Shared task").common != active.common
    with (
        pytest.raises(jobs.JobError, match="took too long"),
        jobs.owned(active.common, active.id),
    ):
        pytest.fail("A replaced task launch started again")


def test_each_clone_keeps_its_own_observation_of_a_shared_pull_request(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = test_daily.git
    git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    cli("link", "86Ab")
    test_daily.github(monkeypatch, [test_daily.pull(title="Latest PR")])
    clone = project.parent / "cached"
    git("clone", "-q", str(project), str(clone))
    git("-C", str(clone), "remote", "set-url", "origin", test_daily.ORIGIN)
    cli("repo", "add", str(clone), "--as", "cached")
    refresh = daily_sources.refresh

    def read(facts: Any, source: Any, *args: Any, **kwargs: Any) -> Any:
        feed, coverage = refresh(facts, source, *args, **kwargs)
        if feed and source == "github" and facts.project.alias == "cached":
            pulls = tuple(
                pull.model_copy(
                    update={
                        "title": "Earlier PR",
                        "state": "merged",
                        "merged_at": datetime.now(UTC),
                    }
                )
                for pull in feed.pulls
            )
            feed = feed.model_copy(update={"pulls": pulls})
            coverage = coverage.model_copy(update={"state": "cached"})
        return feed, coverage

    monkeypatch.setattr(daily_sources, "refresh", read)
    view = cockpit.overview(None, offline=False, quota=None)
    [card] = [card for card in view.cards if card.work.pulls]
    assert card.work.only("client").pulls[0].title == "Latest PR"
    assert card.work.only("cached").pulls[0].title == "Earlier PR"
    end = datetime.now(UTC)
    events = briefing.events((card,), (), end - timedelta(minutes=5), end)
    [merged] = [event for event in events if event.kind == "merged"]
    assert merged.projects == ("cached",) and merged.title == "Earlier PR"


def test_settings_require_the_checkout_the_browser_selected(repos: dict[str, Path]) -> None:
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        send(tab, "today", saved=True).raise_for_status()
        workspace = send(tab, "settings", action="projects").raise_for_status().json()
        [selected] = [row for row in workspace["projects"] if row["key"] == "api"]
        wanted = {"action": "inspect", "project": "api", "mark": selected["mark"]}
        send(tab, "settings", **wanted).raise_for_status()
        cli("repo", "remove", "api")
        cli("repo", "add", str(repos["web"]), "--as", "api")
        assert send(tab, "settings", **wanted).status_code == 400


def test_a_standup_and_a_summary_use_only_the_project(repos: dict[str, Path]) -> None:
    cli("project", "create", "Payments", "api", "shared")
    cli("project", "create", "Later")
    key = repo_groups.find("Payments").id
    for name, root in repos.items():
        test_daily.git("-C", str(root), "config", "user.email", "dev@example.com")
        test_daily.git("-C", str(root), "config", "user.name", "Developer")
        (root / "new.txt").write_text(name)
        test_daily.git("-C", str(root), "add", "new.txt")
        test_daily.git("-C", str(root), "commit", "-qm", f"Work on {name}")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        seen_page = send(tab, "today").raise_for_status().json()

        def today(**scope: object) -> str:
            return str(send(tab, "standup", **scope).raise_for_status().json()["today"])

        everything = today()
        assert all(name in everything for name in repos)
        part = today(group=repo_groups.bound(key))
        assert "api" in part and "shared" in part and "web" not in part
        loose = today(group=repo_groups.bound("none"))
        assert "web" in loose and "api" not in loose
        assert today(group=repo_groups.bound("Later")) == "[]"
        # The page names the repositories that it knows of. A report never mixes in others.
        [seen] = [p for p in send(tab, "today").json()["projects"]["projects"] if p["id"] == key]
        assert today(group=f"{key}.{seen['mark']}") == part
        cli("project", "add", "Payments", "web")
        assert send(tab, "standup", group=f"{key}.{seen['mark']}").status_code == 400
        cli("project", "remove", "Payments", "web")
        # Neither a deleted project nor two answers at once can mean everything.
        exact = repo_groups.bound(key)
        for wrong in ({"group": f"{'0' * 12}.{'0' * 8}"}, {"group": exact, "project": "web"}):
            assert send(tab, "standup", **wrong).status_code == 400
        # A page that lost the list of projects cannot say which repositories it means.
        assert send(tab, "standup", group=key).status_code == 400

        # "Got it" covers what was on screen, and nothing else.
        left = datetime.now(UTC) - timedelta(hours=2)
        visits._save(lambda _: Visits(pages={"": Visit(looked=left)}))
        read = {
            "read": left.isoformat(),
            "projects": ["api", "shared"],
            "marks": {name: seen_page["marks"][name] for name in ("api", "shared")},
        }
        assert send(tab, "brief", **read).status_code == 200
        assert visits._load().pages[""].read_projects == (("api", "shared"),)
        assert send(tab, "brief", **read | {"projects": ["absent"]}).status_code == 400
        unrestricted = {"projects": None, "marks": None, "registered": seen_page["registered"]}
        assert send(tab, "brief", **read | unrestricted).status_code == 200
        assert visits._load().pages[""].left is None
        # Another repository takes a name that this page shows.
        old = {"project": "web", "mark": seen_page["marks"]["web"]}
        assert "web" in today(**old)
        for name in ("web", "shared"):
            cli("repo", "remove", name)
        cli("repo", "add", str(repos["shared"]), "--as", "web")
        assert send(tab, "standup", **old).status_code == 400
        assert send(tab, "brief", **read | unrestricted).status_code == 400
        with httpx.Client(base_url=ui.origin, trust_env=False, headers=tab.headers) as other_tab:
            changed = send(other_tab, "today").raise_for_status().json()
        assert send(tab, "standup", **old).status_code == 400
        assert send(tab, "report", **old).status_code == 400
        assert send(tab, "tasks", action="list", **old).status_code == 400
        assert send(tab, "tasks", action="read", task="001", **old).status_code == 400
        assert "1 commit" in today(project="web", mark=changed["marks"]["web"])
        assert (
            send(
                tab, "tasks", action="create", **old, draft={"title": "Old", "body": ""}
            ).status_code
            == 400
        )
        assert send(tab, "plans", action="start", **old, brief="Old brief").status_code == 400


def test_chat_rebuilds_shared_work_context_from_its_own_repositories(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = test_daily.git
    git("remote", "add", "origin", test_daily.ORIGIN)
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    cli("link", "86Ab")
    test_daily.github(
        monkeypatch,
        [
            test_daily.pull(title="Public PR"),
            test_daily.pull(108, title="Unassigned PR", viewerDidAuthor=False, headRefName="other"),
        ],
    )

    clone = project.parent / "observer"
    git("clone", "-q", "--local", str(project), str(clone))
    git("-C", str(clone), "remote", "set-url", "origin", test_daily.ORIGIN)
    cli("repo", "add", str(clone), "--as", "observer")
    cli("project", "create", "Both", "client", "observer")
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    answer = Mock(return_value=test_ask_chat.reply())
    monkeypatch.setattr(api, "ask", answer)

    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        reading = send(tab, "today").raise_for_status().json()
        [card] = [c for c in reading["cards"] if c["work"]["task"] and c["work"]["pulls"]]
        assert card["work"]["parts"]["observer"]["lists"] is False
        page = {
            "name": "Work",
            "project": "observer",
            "work": [card["key"], *card["aliases"]],
            "subject": "Retry checkout",
            "task": "86Ab",
            "pr": 999,
        }
        turn = test_ask_chat.TURN | {"page": page}
        send(
            tab, "chat", **turn, repo="observer", mark=reading["marks"]["observer"]
        ).raise_for_status()
        prompt = answer.call_args.args[0].prompt
        context = json.loads(prompt.splitlines()[-1])["page"]
        assert context["subject"] == "PR #107 · Public PR"
        assert context["pr"] == 107 and context["task"] is None
        assert "Retry checkout" not in prompt and "86Ab" not in prompt

        send(tab, "chat", **turn, group=repo_groups.bound("Both")).raise_for_status()
        prompt = answer.call_args.args[0].prompt
        context = json.loads(prompt.splitlines()[-1])["page"]
        assert context["subject"] == "PAY-142 · Retry checkout"
        assert context["pr"] == 107 and context["task"] == "86Ab"

        [unassigned] = [
            c
            for c in reading["cards"]
            if c["work"]["pulls"] and c["work"]["pulls"][0]["key"]["number"] == 108
        ]
        page = {"name": "Work", "project": "observer", "work": [unassigned["key"]]}
        send(
            tab, "chat", **turn | {"page": page}, repo="observer", mark=reading["marks"]["observer"]
        ).raise_for_status()
        context = json.loads(answer.call_args.args[0].prompt.splitlines()[-1])["page"]
        assert context["pr"] == 108 and context["subject"] == "PR #108 · Unassigned PR"


def test_a_project_repository_reference_checks_membership_on_every_command(
    repos: dict[str, Path],
) -> None:
    cli("project", "create", "Payments", "api", "shared")
    reference = f"api@{repo_groups.bound('Payments')}"
    assert "Work on api" in cli("today", "--repo", reference)
    assert {p.alias for p in repo_groups.covered(reference)} == {"api"}
    cli("project", "remove", "Payments", "api")
    assert "have changed" in cli("today", "--repo", reference, ok=False)
    assert "Work on api" in cli("today", "--repo", "api")


def test_a_chat_reads_only_the_project(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api", "shared")
    key = repo_groups.find("Payments").id
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    answer = Mock(return_value=test_ask_chat.reply())
    monkeypatch.setattr(api, "ask", answer)
    turn = test_ask_chat.TURN | {"page": {"name": "Today"}}
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        send(tab, "today")
        assert send(tab, "chat", **turn, group=f"{key}.{'0' * 8}").status_code == 400
        assert send(tab, "chat", **turn, group=key).status_code == 400
        exact = repo_groups.bound(key)
        assert send(tab, "chat", **turn, group=exact).status_code == 200
        prompt = answer.call_args.args[0].prompt
        assert "Work on api" in prompt and "Work on shared" in prompt
        assert "Work on web" not in prompt and '"projects": ["api", "shared"]' in prompt
        for wrong in (
            {"group": f"{'0' * 12}.{'0' * 8}"},
            {"group": exact, "repo": "web"},
            {"group": exact, "page": {"name": "Task", "project": "web"}},
        ):
            assert send(tab, "chat", **turn | wrong).status_code == 400
    with CockpitServer("api", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        assert send(tab, "chat", **turn, group=exact).status_code == 400
    assert answer.call_count == 1


def test_removing_a_project_member_stops_a_follow_up_chat_lookup(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api", "shared")
    exact = repo_groups.bound("Payments")
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))

    def respond(*args: object, **kwargs: object) -> Any:
        cli("project", "remove", "Payments", "api")
        return test_ask_chat.reply(lookup={"project": "api", "task": "007"})

    answer = Mock(side_effect=respond)
    monkeypatch.setattr(api, "ask", answer)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        turn = test_ask_chat.TURN | {"page": {"name": "Today"}, "group": exact}
        assert send(tab, "chat", **turn).status_code == 400
        answer.assert_called_once()


def test_a_chat_about_all_repositories_keeps_the_registry_the_tab_read(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    answer = Mock(return_value=test_ask_chat.reply())
    monkeypatch.setattr(api, "ask", answer)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        projects = send(tab, "today").raise_for_status().json()["projects"]
        turn = test_ask_chat.TURN | {"page": {"name": "Today"}, "mark": projects["registered"]}
        send(tab, "chat", **turn).raise_for_status()
        cli("repo", "remove", "api")
        assert send(tab, "chat", **turn).status_code == 400
        answer.assert_called_once()


def test_a_damaged_projects_file_leaves_all_repository_chat_available(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api")
    test_repo_groups.saved().write_text("{damaged")
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CLAUDE]))
    answer = Mock(return_value=test_ask_chat.reply())
    monkeypatch.setattr(api, "ask", answer)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        ui.attended = True
        view = send(tab, "today").raise_for_status().json()
        assert view["projects"]["problem"]
        turn = test_ask_chat.TURN | {"page": {"name": "Today"}}
        assert send(tab, "chat", **turn).status_code == 400
        send(tab, "chat", **turn, mark=view["registered"]).raise_for_status()
        answer.assert_called_once()


def test_saved_work_never_appears_under_another_repository(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An alias can move to another repository between two readings."""
    root = repos["api"]
    (root / "secret.txt").write_text("api")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        assert str(root) in send(tab, "today").text
        assert str(root) in send(tab, "today", saved=True).text
        cli("repo", "remove", "api")
        cli("repo", "add", str(repos["web"]), "--as", "api")
        shown = send(tab, "today", saved=True)
        assert shown.json()["saved"] and str(root) not in shown.text

        # The same while GitHub answers. The work and the projects always name one registry.
        read = cockpit.overview
        turns: list[None] = []

        def move(*args: Any, **kwargs: Any) -> Any:
            found = read(*args, **kwargs)
            if not turns or endless:
                turns.append(None)
                cli("repo", "remove", "api")
                cli("repo", "add", str([root, repos["web"]][len(turns) % 2]), "--as", "api")
            return found

        endless = False
        monkeypatch.setattr(cockpit, "overview", move)
        assert str(repos["web"]) in str(send(tab, "today").json()["cards"]) and len(turns) == 1
        endless = True
        assert send(tab, "today").status_code == 400


def test_a_conversation_about_a_project_belongs_to_all_of_it(
    repos: dict[str, Path], finish: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api", "shared")
    key = repo_groups.find("Payments").id
    monkeypatch.setattr(AbstractAITool, "detect_installed", staticmethod(lambda: [AIToolID.CODEX]))
    talk = Mock(return_value=0)
    monkeypatch.setattr(terminal, "converse", talk)
    wanted = {"action": "ask", "choice": {"tool": "codex"}, "group": repo_groups.bound(key)}
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        # The command for another terminal asks for the same repositories, or for none.
        command = shlex.split(send(tab, "ask", **wanted).json()["command"])
        exact = command[command.index("--project") + 1]
        assert exact.startswith(f"{key}.") and "api" in cli("ask", "--json", "--project", exact)
        cli("project", "add", "Payments", "web")
        assert "have changed" in cli("ask", "--json", "--project", exact, ok=False)
        with pytest.raises(personal.PersonalError, match="have changed"):
            ask.bound(ask.named(Scope(project=exact)))
        assert "have changed" in cli("ui", "--no-open", "--project", exact, ok=False)
        cli("project", "remove", "Payments", "web")
        ui.hosts = ui.launches = True
        pending = send(tab, "ask", **wanted).json()
        assert jobs.load(Path.home(), pending["job"]).project == "Payments"
        # One of its repositories must not leave while a question about it is open.
        with pytest.raises(personal.PersonalError, match="still running"):
            registration.remove("shared")
        cli("project", "rename", "Payments", "Shop")
        # It keeps the repositories that it began with. What joins stops its reads instead.
        request = jobs.load(Path.home(), pending["job"]).request
        assert isinstance(request, AskOperation) and request.scope and request.scope.project
        fixed = request.scope.project
        assert "api" in cli("today", "--project", fixed, "--json")
        cli("project", "add", "Shop", "web")
        for view in ("today", "status", "jobs"):
            assert "have changed" in cli(view, "--project", fixed, ok=False)
        [open_now] = job_views.recent(None).jobs
        assert open_now.projects == ("api", "shared")
        cli("project", "remove", "Shop", "web")
        done = finish(pending, True)
        assert "Reads\nShop" in done["facts"] and talk.called
        # A smaller view would show a conversation about work that it hides.
        assert not job_views.recent("api").jobs and len(job_views.recent(None).jobs) == 1
        # One about everything can also read what comes later, so no narrower view has it.
        mark = repo_groups.mark(personal.registry().projects)
        whole = send(tab, "ask", **wanted | {"group": None, "mark": mark}).json()
        assert [j.projects for j in job_views.recent(None).jobs if j.id == whole["job"]] == [None]
        finish(whole, True)
        gone = send(tab, "ask", **wanted, question="Again?").json()
        cli("project", "delete", "Shop")
        job_worker.main(str(Path.home()), gone["job"])
        ended = jobs.load(Path.home(), gone["job"])
        assert ended.state == "failed" and "Unknown project" in ended.message and not ended.facts
        # Another repository with the name of one that has left is not what it was about.
        cli("repo", "remove", "api")
        cli("repo", "add", str(repos["web"]), "--as", "api")
        kept = {j.id: j.projects for j in job_views.recent(None).jobs}
        assert kept[pending["job"]] is None
    with CockpitServer("api", offline=False, quota=None) as ui, browser(ui) as tab:
        assert send(tab, "ask", **wanted).status_code == 400
    assert talk.call_count == 2

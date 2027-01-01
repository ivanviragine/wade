"""Browser jobs with real processes, terminals and saved answers."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from crossby import api
from typer.testing import CliRunner

from tests.integration import test_delivery_status, test_planning
from tests.integration.delivery_project import PASS, fake_writer
from tests.integration.test_cockpit_actions import browser, select
from tests.integration.test_delivery import SUBMIT, Host, change_base, invoke, response
from wade.cli.main import app
from wade.config.loader import ConfigError
from wade.models.cockpit import JobAnswer
from wade.models.cockpit_settings import ApplySettings, SetupOperation
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.job import Answer, Fact, Job, JobRequest, JobState, Question
from wade.services import (
    approval,
    associations,
    briefing,
    cockpit,
    cockpit_actions,
    cockpit_settings,
    job_views,
    job_worker,
    jobs,
    personal,
    registration,
)
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import handoff, records
from wade.utils import safe_state

host = test_delivery_status.host
_CONFIRM = approval.confirm_action
_CHILD = Path(__file__).with_name("job_child.py")
pytestmark = pytest.mark.skipif(not api.pty_supported(), reason="Jobs need a POSIX terminal")


def until(check: Callable[[], Any], seconds: float = 30) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError("Timed out")


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class Page:
    """The requests one browser tab makes, without a tracker refresh."""

    def __init__(self, server: CockpitServer, tab: httpx.Client) -> None:
        self.server = server
        self.tab = tab

    def job(self, job_id: str) -> dict[str, Any]:
        shown = self.tab.post("/api/jobs", json={"open": [job_id]}).raise_for_status()
        listed = shown.json()["jobs"]
        [found] = [job for job in listed if job["id"] == job_id]
        return found

    def question(self, job_id: str) -> dict[str, Any]:
        found: dict[str, Any] = until(lambda: self.job(job_id)["question"])
        return found

    def answer(self, job_id: str, question: str, **value: Any) -> dict[str, Any]:
        reply = {"job": job_id, "answer": {"question": question, **value}}
        body: dict[str, Any] = self.tab.post("/api/answer", json=reply).raise_for_status().json()
        return body

    def command(self, job_id: str, action: str, terminal: str | None = None) -> dict[str, Any]:
        terminal = terminal or self.job(job_id)["terminal"]
        request = {"job": job_id, "action": action, "terminal": terminal}
        body: dict[str, Any] = self.tab.post("/api/job", json=request).raise_for_status().json()
        return body


@pytest.fixture
def page(host: Host, monkeypatch: pytest.MonkeyPatch) -> Iterator[Page]:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    monkeypatch.setattr(approval, "confirm_action", _CONFIRM)
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.launches = True
        yield Page(ui, tab)


def deliver(page: Page, monkeypatch: pytest.MonkeyPatch, act: Callable[[str], None]) -> Job:
    """Run the job on the main thread, where fixtures apply, while a tab answers it."""
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    [control] = [
        control["id"]
        for card in page.tab.post("/api/today").raise_for_status().json()["cards"]
        if card["work"]["task"] and card["work"]["task"]["key"]["task_id"] == "42"
        for control in card["controls"]
        if control["kind"] == "start"
    ]
    job_id = page.tab.post("/api/action", json={"id": control}).json()["job"]
    problems: list[BaseException] = []

    def visit() -> None:
        try:
            act(job_id)
        except BaseException as exc:
            problems.append(exc)
            page.command(job_id, "stop")

    tab = threading.Thread(target=visit)
    tab.start()
    common = personal.by_alias("client").common_dir
    job_worker.main(str(common), job_id)
    tab.join()
    if problems:
        raise problems[0]
    return jobs.load(common, job_id)


def test_browser_approves_a_task_and_finishes_its_writer(
    host: Host, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\nexec sleep 60")

    def act(job_id: str) -> None:
        asked = page.question(job_id)
        assert asked["kind"] == "confirm" and asked["text"].startswith("Start this work?")
        assert "wade/42" in asked["details"]
        # A page that never opened this action still gets what the question approves.
        [listed] = page.tab.post("/api/jobs", json={}).json()["jobs"]
        assert listed["launch"] == "pending"
        assert listed["question"] and "Writer" in {fact["label"] for fact in listed["facts"]}
        config = host.root / ".wade.yml"
        rules = config.read_text()
        config.write_text(rules + "\nexclude: {branches: ['wade/42']}\n")
        assert page.job(job_id)["subject"] == "Excluded work" and not page.job(job_id)["question"]
        config.write_text(rules)
        facts = {fact["label"]: fact["value"] for fact in page.job(job_id)["facts"]}
        assert "claude" in facts["Writer"]
        assert not host.mutations
        # Another tab, a dismissed question and a wrong shape never approve anything.
        assert page.answer(job_id, uuid4().hex, approved=True)["message"].startswith("This quest")
        assert page.answer(job_id, asked["id"], approved=True, text="yes")["refused"]
        assert page.answer(job_id, asked["id"], approved=True)["message"] == "Answer saved."
        assert page.answer(job_id, asked["id"], approved=False)["message"] != "Answer saved."
        until(lambda: page.job(job_id)["phase"] == "published")
        view = page.job(job_id)
        assert view["can_finish"] and view["ready"] and view["pr"].endswith("/pull/107")
        assert "Ready for review" in view["message"] and view["branch"] == "wade/42"
        for text in (page.tab.post("/api/jobs", json={}).text, page.tab.post("/api/today").text):
            assert str(host.root.parent) + "/tools" not in text and "session" not in text
        address = page.command(job_id, "terminal")["terminal_url"]
        assert address.startswith("http://127.0.0.1:")
        # Only the job offers this terminal. Its checks also cover an unattended page.
        cards = page.tab.post("/api/today").json()["cards"]
        assert not any(c["kind"] == "terminal" for card in cards for c in card["controls"])
        page.command(job_id, "finish")

    job = deliver(page, monkeypatch, act)
    assert job.state == "done" and "Ready for review" in job.message
    run = host.saved()
    [writer] = [a for a in run.attempts if a.stage == "writer"]
    assert run.phase == "published" and writer.outcome == "succeeded"
    assert run.writer is None and run.controller is None
    # An earlier v2 build rejects fields it does not know.
    [record] = (job.common / ".wade/delivery/runs").glob("*.json")
    assert "job" not in json.loads(record.read_text())
    assert not page.job(job.id)["live"]
    assert "No browser actions" in CliRunner().invoke(app, ["jobs"]).output


def test_browser_decision_is_shared_with_the_cli_and_the_first_answer_stands(
    host: Host, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")

    def advance(req: api.AskRequest) -> api.AskResult:
        change_base(host, "feature.py", "feature")
        host.review.side_effect = None
        return response(PASS)

    host.review.side_effect = advance

    def act(job_id: str) -> None:
        page.answer(job_id, page.question(job_id)["id"], approved=True)
        # The writer closed on its own. The same job keeps the decision open.
        asked = until(lambda: (j := page.job(job_id))["phase"] == "decision" and j["question"])
        assert "Allow one more" in asked["text"]
        assert page.job(job_id)["state"] == "waiting"
        assert "waiting for you" in CliRunner().invoke(app, ["jobs"]).output
        saved = page.answer(job_id, asked["id"], approved=True)["message"]
        assert "Decision saved" in saved

    job = deliver(page, monkeypatch, act)
    assert job.state == "done" and "Ready for review" in job.message
    assert job.launch is None
    assert host.saved().attempts[-1].round == 2


def test_stop_keeps_the_work_and_cancels_only_the_session(
    host: Host, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = "trap '' HUP TERM\necho $$ > ../pid\necho first > fix.py\nwhile :; do sleep 0.1; done"
    fake_writer(host.root, monkeypatch, script)
    record = host.root.parent / "pid"

    def act(job_id: str) -> None:
        page.answer(job_id, page.question(job_id)["id"], approved=True)
        until(record.exists)
        page.command(job_id, "stop")

    job = deliver(page, monkeypatch, act)
    assert job.state == "stopped"
    until(lambda: gone(int(record.read_text())), 10)
    run = host.saved()
    assert run.attempts[-1].outcome == "cancelled" and run.controller is None
    assert (run.checkout / "fix.py").read_text() == "first\n"


def test_declining_in_the_browser_creates_nothing(
    host: Host, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = deliver(
        page,
        monkeypatch,
        lambda job_id: page.answer(job_id, page.question(job_id)["id"], approved=False) and None,
    )
    assert job.state == "done" and "declined" in job.message
    assert job.launch == page.job(job.id)["launch"] == "declined"
    [event] = briefing.events((), job_views.recent("client").jobs, job.created, job.updated)
    assert event.kind == "declined" and event.text == f"{job.label} declined"
    assert not host.mutations and not records.history(job.common)


@pytest.fixture
def start(host: Host, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Job]]:
    """Real detached processes with a scripted action instead of a delivery."""
    test_delivery_status.register(monkeypatch)
    started: list[Job] = []

    def launch(action: str, *, work: str = "") -> Job:
        folder = str(host.root.parent)
        monkeypatch.setattr(
            jobs,
            "_command",
            lambda job: [sys.executable, str(_CHILD), str(job.common), job.id, action, folder],
        )
        task = TaskKey(provider=ProviderID.MARKDOWN, scope="tasks", task_id="42")
        target = JobRequest(kind="start", registration=personal.by_alias("client"), task=task)
        started.append(jobs.start(target, label="Start task", subject="Example", work=work))
        return started[-1]

    yield launch
    for job in started:
        if jobs.live(latest := jobs.load(job.common, job.id)):
            jobs.request(latest, "stop")
            until(lambda latest=latest: not jobs.held(latest.common, latest.id))


def reload(job: Job) -> Job:
    return jobs.load(job.common, job.id)


def test_concurrent_answers_have_one_winner(start: Callable[[str], Job], host: Host) -> None:
    job = start("ask")
    question = until(lambda: reload(job).question)
    assert question.text == "What should it do?" and question.notes == ("Some context",)
    receipts: list[str] = []

    def reply(text: str) -> None:
        value = Answer(question=question.id, approved=True, text=text * 32_000)
        receipts.append(jobs.answer(job.common, job.id, value))

    tabs = [threading.Thread(target=reply, args=(text,)) for text in "éabc"]
    for tab in tabs:
        tab.start()
    for tab in tabs:
        tab.join()
    assert receipts.count("accepted") == 1
    done = until(lambda: (j := reload(job)).ended and j)
    assert done.state == "done"
    text = (host.root.parent / "answer").read_text()
    assert len(text) == 32_000 and len(set(text)) == 1


@pytest.mark.parametrize("tool", ["stubborn", "panel"])
@pytest.mark.parametrize("how", ["stop", "kill"])
def test_a_tool_that_ignores_hangups_never_outlives_its_job(
    start: Callable[[str], Job], host: Host, how: str, tool: str
) -> None:
    job = start(tool)
    record = host.root.parent / "pid"
    until(lambda: record.exists() and record.read_text().strip())
    pid = int(record.read_text())
    live = until(lambda: (j := reload(job)).terminal and j)
    assert jobs.live(live) and live.owner and not gone(pid)
    assert jobs.address(live)
    if how == "stop":
        listed = CliRunner().invoke(app, ["jobs"]).output
        assert listed.startswith(job.id[:8]) and "Example" in listed
        assert "Stopping" in CliRunner().invoke(app, ["jobs", "stop", job.id[:8]]).output
    else:
        os.kill(live.owner, signal.SIGKILL)
    until(lambda: gone(pid), 15)
    until(lambda: not jobs.held(job.common, job.id))
    ended = reload(job)
    assert not jobs.live(ended) and jobs.address(ended) is None
    [view] = job_views.recent("client").jobs
    assert view.state == ("stopped" if how == "stop" else "interrupted")
    assert not view.live and not view.terminal and not view.question
    with pytest.raises(jobs.JobError, match="ended"):
        jobs.request(ended, "stop")


@pytest.mark.parametrize("earlier", [0, 1])
def test_an_action_that_ends_during_a_reading_is_not_interrupted(
    start: Callable[[str], Job], monkeypatch: pytest.MonkeyPatch, earlier: int
) -> None:
    job = start("ask")
    until(lambda: reload(job).question)
    held, checks = jobs.held, 0

    def ends(common: Path, job_id: str) -> bool:
        """It finishes after its record was read and before this look at its process."""
        nonlocal checks
        checks += 1
        if checks == earlier + 1:
            jobs.request(job, "stop")
            until(lambda: not held(common, job_id))
        return held(common, job_id)

    monkeypatch.setattr(jobs, "held", ends)
    [view] = job_views.recent("client").jobs
    # The page announces a result once, so a wrong one would hide the real one.
    assert view.state == ("waiting" if view.live else "stopped")
    [view] = job_views.recent("client").jobs
    assert not view.live and view.state == "stopped"


def test_a_reused_pid_never_looks_like_the_owner(start: Callable[[str], Job]) -> None:
    job = start("ask")
    until(lambda: reload(job).question)
    owner = reload(job).owner
    assert owner
    os.kill(owner, signal.SIGKILL)
    until(lambda: not jobs.held(job.common, job.id))
    dead = reload(job)
    dead.owner = os.getpid()  # The number now belongs to someone else.
    jobs.save(dead)
    assert not jobs.live(reload(job))
    assert dead.question
    late = Answer(question=dead.question.id, approved=True, text="too late")
    assert jobs.answer(job.common, job.id, late) == "stale"


def test_only_an_attended_page_continues_a_waiting_action(
    start: Callable[[str], Job], host: Host
) -> None:
    job = start("ask")
    question = until(lambda: reload(job).question)
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui) as tab:
        page = Page(ui, tab)
        ui.attended = False
        assert page.job(job.id)["question"]
        refused = page.answer(job.id, question.id, approved=True, text="From an agent")
        assert refused["refused"] and "your own terminal" in refused["message"]
        assert page.command(job.id, "terminal")["refused"]
        # An offline page may watch an earlier delivery, never approve its next step.
        ui.attended = ui.hosts = True
        refused = page.answer(job.id, question.id, approved=True, text="Go on")
        assert refused["refused"] and "--offline" in refused["message"]
        assert reload(job).question
        assert "Stopping" in page.command(job.id, "stop")["message"]
    until(lambda: not jobs.held(job.common, job.id))
    assert reload(job).state == "stopped" and not (host.root.parent / "answer").exists()


def test_an_action_ends_when_its_repository_is_gone(
    host: Host, start: Callable[[str], Job]
) -> None:
    job = start("ask")
    owner = until(lambda: reload(job).question and reload(job).owner)
    moved = host.root.with_name("moved")
    host.root.rename(moved)
    try:
        until(lambda: gone(owner), 10)
    finally:
        moved.rename(host.root)


def test_a_new_exclusion_hides_a_running_action_but_never_its_stop(
    start: Callable[[str], Job], host: Host
) -> None:
    job = start("ask")
    question = until(lambda: reload(job).question)
    config = host.root / ".wade.yml"
    rules = config.read_text()
    config.write_text(rules + "\nexclude: {tasks: ['42']}\n")
    [view] = job_views.recent("client").jobs
    shown = view.model_dump_json()
    assert view.live and "Excluded work" in shown and not view.question and not view.tool
    assert job.label not in shown  # A resume label can name the task or PR.
    assert "Example" not in shown and question.text not in shown
    reply = JobAnswer(job=job.id, answer=Answer(question=question.id, approved=True, text="x"))
    with pytest.raises(jobs.JobError, match="only stop it"):
        job_views.answer("client", reply)
    assert "Stopping" in CliRunner().invoke(app, ["jobs", "stop", job.id[:8]]).output
    until(lambda: not jobs.held(job.common, job.id))
    assert not job_views.recent("client").jobs
    [ended] = job_views.recent("client", (job.id,)).jobs  # Its panel is still open.
    assert not ended.live and ended.subject == "Excluded work" and ended.label != job.label
    config.write_text(rules)
    [back] = job_views.recent("client").jobs
    assert back.subject == "Example" and back.tool == "claude"
    assert isinstance(job.request, JobRequest) and job.request.task
    associations.withheld(job.common, job.request.task, update=True)  # Its list moved.
    config.write_text(rules + "\nexclude: {tasks: ['7']}\n")
    assert not job_views.recent("client").jobs


def test_an_action_that_never_started_says_so(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    test_delivery_status.register(monkeypatch)
    monkeypatch.setattr(jobs, "_command", lambda job: ["false"])
    target = JobRequest(kind="start", registration=personal.by_alias("client"))
    job = jobs.start(target, label="Start task", subject="Example")
    failed = until(lambda: (j := reload(job)).ended and j, 10)
    assert failed.state == "failed" and "could not start" in failed.message


def test_two_servers_start_the_same_task_once(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    together = threading.Barrier(2)
    history = jobs.history

    def slow(commons: list[Path]) -> list[Job]:
        found = history(commons)
        time.sleep(0.2)  # Long enough for the other server to look as well.
        return found

    monkeypatch.setattr(jobs, "history", slow)
    started: list[str] = []

    def click() -> None:
        view = cockpit.overview("client", offline=False, quota=None)
        op = cockpit_actions.select(view, select(view, "start"))
        together.wait()
        started.append(cockpit_actions.launch(op).id)

    servers = [threading.Thread(target=click) for _ in range(2)]
    for server in servers:
        server.start()
    for server in servers:
        server.join()
    assert len(started) == 2 and len(set(started)) == 1


def test_a_late_finish_never_closes_the_next_tool(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    project = personal.by_alias("client")
    request = JobRequest(kind="start", registration=project)
    job = Job(project="client", label="", subject="", common=project.common_dir, request=request)
    monkeypatch.setattr(jobs, "_current", job)
    monkeypatch.setattr(jobs, "live", lambda job: True)
    with jobs.terminal("first", 1, host.root, can_finish=True):
        earlier = job.model_copy()  # Another tab checked its click here, then sent it late.
        assert earlier.terminal and not jobs.finishing()
    with jobs.terminal("second", 2, host.root, can_finish=True):
        assert job.terminal
        jobs.request(job, "finish", job.terminal.id)
        jobs.request(earlier, "finish", earlier.terminal.id)
        assert jobs.finishing()
    with jobs.terminal("third", 3, host.root, can_finish=True):
        assert not jobs.finishing()


def test_a_slow_process_never_runs_beside_its_replacement(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
    monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
    task = TaskKey(provider=ProviderID.CLICKUP, scope="team", task_id="86ab")
    project = personal.by_alias("client")
    asked = JobRequest(kind="start", registration=project, task=task, list_id="1")
    first = jobs.launch(asked, label="Start task", subject="Example")
    # The tracker moved the task to another list since the first click.
    moved = asked.model_copy(update={"list_id": "2"})
    assert jobs.launch(moved, label="Start task", subject="Example").id == first.id
    monkeypatch.setattr(jobs, "_STARTING", timedelta(0))
    second = jobs.launch(asked, label="Start task", subject="Example")
    assert second.id != first.id and reload(first).state == "failed"
    with pytest.raises(jobs.JobError, match="already ran"):
        job_worker.main(str(first.common), first.id)


def test_a_stop_is_reported_and_never_splits_a_change(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    project = personal.by_alias("client")
    steps: list[str] = []

    def record() -> Job:
        request = JobRequest(kind="start", registration=project)
        job = Job(project="", label="", subject="", common=project.common_dir, request=request)
        jobs.save(job)
        return job

    early, saving = record(), record()
    jobs.request(early, "stop")  # Before its process could begin.
    with pytest.raises(jobs.Stopped), jobs.owned(early.common, early.id):
        time.sleep(10)
    assert reload(early).state == "stopped" and "preserved" in reload(early).message
    with (
        pytest.raises(jobs.Stopped),
        jobs.owned(saving.common, saving.id) as job,
        jobs.uninterrupted(),
    ):
        jobs.request(job, "stop")
        until(lambda: jobs._deferred)
        steps.append("second file")
    assert steps and "after this change was saved" in reload(saving).message


def test_unregistering_waits_for_running_actions(
    start: Callable[[str], Job], host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    change = registration.remove("client")
    both = change.model_copy(update={"after": change.before})
    assert "client" in "".join(registration.describe(both))
    assert "client" not in "".join(registration.describe(both, only={host.root}))
    job = start("ask")
    until(lambda: reload(job).question)
    with pytest.raises(personal.PersonalError, match="still running"):
        registration.apply(change, command=[], confirm=False)
    invoke("repo", "remove", "client", code=1)
    assert personal.by_alias("client")
    jobs.request(reload(job), "stop")
    until(lambda: not jobs.held(job.common, job.id))
    project = personal.by_alias("client")
    save = ApplySettings(action="apply", project="client", key="0" * 20)
    clicked = SetupOperation(
        root=project.root, common_dir=project.common_dir, alias="client", request=save
    )

    launching = jobs.launching

    def refuse(common: Path) -> object:
        if common == project.common_dir:
            raise safe_state.StateFileUnsafeError("Read-only")
        return launching(common)

    monkeypatch.setattr(jobs, "launching", refuse)  # Nothing can start in this checkout.
    invoke("repo", "remove", "client")
    with pytest.raises(ConfigError, match="changed"):
        cockpit_settings.perform(clicked)


def test_results_stay_visible_beside_many_actions_and_leave_nothing_behind(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    project = personal.by_alias("client")

    def record(state: JobState) -> Job:
        job = Job(
            project="client",
            label="Start task",
            subject="Example",
            common=project.common_dir,
            request=JobRequest(kind="start", registration=project),
            state=state,
        )
        jobs.save(job)
        return job

    finished = record("done")
    for _ in range(25):
        record("starting")
    listed = job_views.recent("client").jobs
    assert len(listed) == 26 and listed[-1].id == finished.id
    # An open panel keeps its result, whatever finished since. Only it needs the details.
    finished.facts = (Fact(label="Settings", value="A long file"),)
    jobs._ended.clear()
    jobs.save(finished)
    for _ in range(20):
        record("done")
    assert finished.id not in {view.id for view in job_views.recent("client").jobs}
    away = (finished.updated - timedelta(seconds=1), finished.updated)
    assert finished.id in {view.id for view in job_views.recent("client", absence=away).jobs}
    [shown] = [v for v in job_views.recent("client", (finished.id,)).jobs if v.id == finished.id]
    assert shown.facts == finished.facts
    assert not any(view.facts for view in job_views.recent("client").jobs)
    assert CliRunner().invoke(app, ["jobs", "stop", ""]).exit_code

    # The process died between reading an answer and removing it.
    question = Question(kind="text", text="What should it do?")
    folder = ("delivery", "job-requests")
    name = jobs._reply(finished.id, question.id)
    safe_state.atomic_write_state_file(project.common_dir, folder, name, b"PRIVATE")
    jobs._discard(finished)
    left = [p for p in (project.common_dir / ".wade").rglob("*") if finished.id in p.name]
    assert not left


def test_page_can_save_an_entire_requirements_diff(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    project = personal.by_alias("client")
    question = Question(kind="confirm", text="Use this plan?", details="a" * 1_100_000)
    job = Job(
        project="client",
        label="Review changes",
        subject="Plan",
        common=project.common_dir,
        request=JobRequest(kind="start", registration=project),
        question=question,
    )
    jobs.save(job)
    assert jobs.load(job.common, job.id).question == question


def test_an_agent_can_run_a_page_job(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    test_delivery_status.register(monkeypatch)
    project = personal.by_alias("client")
    job = Job(
        project="client",
        label="Start task",
        subject="Example",
        common=project.common_dir,
        request=JobRequest(kind="start", registration=project),
    )
    jobs.save(job)
    command = [sys.executable, "-I", "-m", "wade.services.job_worker", str(job.common), job.id]
    assert jobs._command(job) == command
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(job_worker, "perform", lambda current: setattr(current, "state", "done"))
    job_worker.main(str(job.common), job.id)
    assert jobs.load(job.common, job.id).state == "done"
    with pytest.raises(jobs.JobError, match="already ran"):
        job_worker.main(str(job.common), job.id)


def test_lifetime_lock_is_released_by_the_kernel_and_probes_do_not_collide(tmp_path: Path) -> None:
    folder = ("delivery", "jobs")
    assert not safe_state.state_file_held(tmp_path, folder, "one.lock")
    with safe_state.hold_state_file(tmp_path, folder, "one.lock"):
        assert safe_state.state_file_held(tmp_path, folder, "one.lock")
        child = subprocess.Popen(["sleep", "5"])
    try:
        assert not safe_state.state_file_held(tmp_path, folder, "one.lock")
    finally:
        child.kill()
        child.wait()


def test_planner_and_writer_each_get_a_browser_terminal(
    host: Host, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = host.root.parent / "PLAN.md"
    source.write_text(test_planning.PLAN)
    issues = host.root / "ISSUES.md"
    issues.write_text(issues.read_text().replace("complexity:easy", "complexity:medium", 1))
    host.review.side_effect = [response(test_planning.CLEAN), response(PASS)]
    submit = f'{SUBMIT} --plan - < "{source}"\nexec sleep 60'
    test_planning.planner(host, monkeypatch, submit)
    seen: list[str] = []

    def act(job_id: str) -> None:
        page.answer(job_id, page.question(job_id)["id"], approved=True)
        until(lambda: page.job(job_id)["ready"])
        view = page.job(job_id)
        assert view["phase"] == "planning" and "Plan received" in view["message"]
        seen.append(view["terminal"])
        assert page.command(job_id, "terminal")["terminal_url"]
        page.command(job_id, "finish")
        until(lambda: page.job(job_id)["terminal"] not in (None, *seen))  # The writer's own.
        # A tab that still shows the planner cannot close or open the writer.
        late = page.command(job_id, "finish", seen[0])
        assert late["refused"] and "no longer open" in late["message"]
        assert not page.command(job_id, "terminal", seen[0])["terminal_url"]
        assert page.command(job_id, "terminal")["terminal_url"]

    job = deliver(page, monkeypatch, act)
    assert job.state == "done" and "Ready for review" in job.message, job.message
    run = host.saved()
    assert [a.stage for a in run.attempts] == [
        "planner",
        "plan_review",
        "writer",
        "implementation_review",
    ]
    assert run.preview.plan


def test_the_first_delivery_answer_stands_across_terminals(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(host.root, monkeypatch, f"echo first > fix.py\n{SUBMIT} > ../first\n")

    def advance(req: api.AskRequest) -> api.AskResult:
        change_base(host, "feature.py", "feature")
        return response(PASS)

    host.review.side_effect = advance
    invoke("implement", "42")
    run = host.saved()
    assert run.phase == "decision"
    assert "Decision saved" in handoff.decide(run, False).message
    # A different temp folder in another terminal must reach the same lock and answer.
    monkeypatch.setenv("TMPDIR", str(host.root.parent))
    assert "already declined" in handoff.decide(run, True).message
    assert "Decision saved" in handoff.decide(run, False).message
    assert handoff.take_answer(run) and run.phase == "parked"
    assert "Decision declined" in handoff.decide(host.saved(), True).message

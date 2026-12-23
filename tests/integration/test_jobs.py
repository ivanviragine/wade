"""Browser jobs with real processes, terminals and saved answers."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from crossby import api
from typer.testing import CliRunner

from tests.integration import test_delivery_status, test_planning
from tests.integration.delivery_project import PASS, fake_writer
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_delivery import SUBMIT, Host, change_base, invoke, response
from wade.cli.main import app
from wade.models.job import Answer, Job, JobRequest
from wade.services import approval, job_views, job_worker, jobs, personal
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
        listed = self.tab.post("/api/jobs").raise_for_status().json()["jobs"]
        [found] = [job for job in listed if job["id"] == job_id]
        return found

    def question(self, job_id: str) -> dict[str, Any]:
        found: dict[str, Any] = until(lambda: self.job(job_id)["question"])
        return found

    def answer(self, job_id: str, question: str, **value: Any) -> dict[str, Any]:
        reply = {"job": job_id, "answer": {"question": question, **value}}
        body: dict[str, Any] = self.tab.post("/api/answer", json=reply).raise_for_status().json()
        return body

    def command(self, job_id: str, action: str) -> dict[str, Any]:
        body: dict[str, Any] = (
            self.tab.post("/api/job", json={"job": job_id, "action": action})
            .raise_for_status()
            .json()
        )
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
    monkeypatch.setattr(job_worker, "under_agent", lambda: False)
    monkeypatch.setattr(jobs, "_command", lambda job: ["true"])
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
        assert asked["kind"] == "confirm" and "wade/42" in asked["text"]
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
        for text in (page.tab.post("/api/jobs").text, page.tab.post("/api/today").text):
            assert str(host.root.parent) + "/tools" not in text and "session" not in text
        address = page.command(job_id, "terminal")["terminal_url"]
        assert address.startswith("http://127.0.0.1:")
        page.command(job_id, "finish")

    job = deliver(page, monkeypatch, act)
    assert job.state == "done" and "Ready for review" in job.message
    run = host.saved()
    [writer] = [a for a in run.attempts if a.stage == "writer"]
    assert run.phase == "published" and writer.outcome == "succeeded"
    assert run.writer is None and run.controller is None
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
    assert not host.mutations and not records.history(job.common)


@pytest.fixture
def start(host: Host, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], Job]]:
    """Real detached processes with a scripted action instead of a delivery."""
    test_delivery_status.register(monkeypatch)
    started: list[Job] = []

    def launch(action: str) -> Job:
        folder = str(host.root.parent)
        monkeypatch.setattr(
            jobs,
            "_command",
            lambda job: [sys.executable, str(_CHILD), str(job.common), job.id, action, folder],
        )
        target = JobRequest(kind="start", registration=personal.by_alias("client"))
        started.append(jobs.start(target, label="Start task", subject="Example"))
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


@pytest.mark.parametrize("how", ["stop", "kill"])
def test_a_tool_that_ignores_hangups_never_outlives_its_job(
    start: Callable[[str], Job], host: Host, how: str
) -> None:
    job = start("stubborn")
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


def test_an_agent_cannot_run_a_job(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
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
    result = subprocess.run(
        command, env={**os.environ, "CLAUDECODE": "1"}, capture_output=True, text=True
    )
    assert result.returncode and "your own terminal" in result.stderr
    assert jobs.load(job.common, job.id).state == "starting"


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

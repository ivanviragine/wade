"""Real local API, delivery controller and worktrees. Only remote boundaries are fixtures."""

from __future__ import annotations

import shlex
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import typer

from tests.integration import test_daily, test_delivery_status
from tests.integration.delivery_project import fake_writer
from tests.integration.test_daily import cli, git, result
from tests.integration.test_delivery import SUBMIT, Host
from wade.models.cockpit import Click, Operation, Overview
from wade.models.cockpit_settings import StatusRequest
from wade.models.job import Job
from wade.services import cockpit, cockpit_actions, job_worker, jobs, personal
from wade.services.cockpit_server import CockpitServer
from wade.utils.http import HTTPClient

project = test_daily.project
host = test_delivery_status.host


@contextmanager
def browser(server: CockpitServer) -> Iterator[httpx.Client]:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        with httpx.Client(
            base_url=server.origin,
            trust_env=False,
            headers={"Authorization": "Bearer " + server.token, "Origin": server.origin},
        ) as tab:
            yield tab
    finally:
        server.shutdown()
        thread.join()


def refresh(tab: httpx.Client) -> dict[str, str]:
    view = tab.post("/api/today").raise_for_status().json()
    return {ctl["kind"]: ctl["id"] for card in view["cards"] for ctl in card["controls"]}


def select(view: Overview, kind: str, task: str = "42") -> Click:
    [choice] = [
        control
        for card in view.cards
        if card.work.task and card.work.task.key.task_id == task
        for control in card.controls
        if control.kind == kind
    ]
    return Click(id=choice.id)


def execute(op: Operation) -> str:
    """Do the work of a browser job here, so in-process fixtures stay in place."""
    target = cockpit_actions.request(op)
    common = target.registration.common_dir
    job = Job(project=op.control.project, label="", subject="", common=common, request=target)
    with suppress(RuntimeError):
        job_worker.perform(job)
    assert job.ended
    return job.message


def client(project: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    git("remote", "add", "origin", test_daily.ORIGIN)
    git("switch", "-qc", "feature/checkout")
    request = test_daily.clickup(monkeypatch, status="In Progress")
    test_daily.connect()
    test_daily.github(monkeypatch, [test_daily.pull()])
    (project / "code.py").write_text("PRIVATE WORK")
    return request


def test_browser_links_only_the_offered_branch_and_recovers_the_same_checkpoint(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client(project, monkeypatch)
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        current = refresh(tab)
        for payload in (
            {"id": "0" * 32, "task_id": "PAY-142"},
            {"id": current["link"], "task_id": "PAY-142", "path": str(project)},
            {"id": current["start"], "task_id": "other"},
            {"id": current["start"], "approved": True},
        ):
            assert tab.post("/api/action", json=payload).status_code == 400
        git("switch", "-qc", "another")
        link = {"id": current["link"], "task_id": "PAY-142"}
        assert tab.post("/api/action", json=link).status_code == 400
        git("switch", "-q", "feature/checkout")
        assert "Linked to PAY-142" in tab.post("/api/action", json=link).json()["message"]
        assert tab.post("/api/action", json=link).status_code == 400
        before = ui.view
        # Another tab's refresh leaves these buttons working. Their targets are checked again.
        refresh(tab)
        # The page for this checkout stays reachable under its task.
        assert before and ui.view
        [old] = [c.key for c in before.cards if any(x.kind == "link" for x in c.controls)]
        [card] = [c for c in ui.view.cards if old in c.aliases]
        assert card.work.task and card.key != old
        ui.launches = False
        started = tab.post("/api/action", json={"id": current["start"]})
        assert "wade implement -- 86Ab" in started.json()["command"]
        result("park", "--next", "Try a second worker")
        current = refresh(tab)
        (project / "another.py").touch()
        expected = result("resume", "--pr", "107")
        monkeypatch.chdir(project.parent)
        for kind in ("pr", "task"):
            data = tab.post("/api/action", json={"id": current[kind]}).raise_for_status().json()
            assert data["message"] == "Try a second worker"
            assert data["recovery"] == expected and data["recovery"]["notices"]
            assert shlex.split(data["command"]) == ["cd", "--", str(project)]
        response = tab.post("/api/action", json={"id": current["start"]}).json()
        command = f"cd -- {shlex.quote(str(project))} && wade implement -- 86Ab"
        assert response["command"] == command and not response["job"]
        # A suggested status has its own request, bound to the evidence on the page.
        assert tab.post("/api/action", json={"id": current["status"]}).status_code == 400

    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui) as tab:
        assert set(refresh(tab)) == {"task", "pr"}


def test_a_repeated_start_joins_the_running_action(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client(project, monkeypatch)
    cli("link", "PAY-142")
    with CockpitServer("client", offline=False, quota=None) as ui, browser(ui) as tab:
        ui.launches = True
        spawn = Mock(return_value=["true"])
        monkeypatch.setattr(jobs, "_command", spawn)
        monkeypatch.setattr(jobs, "_reap", lambda child, job: child.wait())
        request = {"id": refresh(tab)["start"]}
        [first] = {tab.post("/api/action", json=request).json()["job"] for _ in range(2)}
        # Another tab refreshed. The same work joins the action that already owns it.
        request = {"id": refresh(tab)["start"]}
        assert tab.post("/api/action", json=request).json()["job"] == first
        spawn.assert_called_once()


def test_start_and_resume_reuse_one_controller_until_delivery(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    fake_writer(host.root, monkeypatch, "echo first > fix.py\n")
    monkeypatch.chdir(host.root.parent)

    def act(kind: str) -> str:
        view = cockpit.overview("client", offline=False, quota=None)
        operation = cockpit_actions.select(view, select(view, kind))
        assert cockpit_actions.local_action(operation) is None
        return execute(operation)

    assert act("start")
    assert host.prompt.called
    saved = host.saved()
    assert saved.phase == "parked" and (saved.checkout / "fix.py").exists()
    assert not any(
        card.controls
        for card in cockpit.overview("client", offline=True, quota=None).cards
        if card.work.task and card.work.task.key.task_id == "42"
    )
    fake_writer(host.root, monkeypatch, f"{SUBMIT} > ../first\n")
    assert act("task")
    assert host.saved().phase == "published" and host.saved().id == saved.id
    # A delivered PR has its own actions. Resuming it would only repeat its address.
    view = cockpit.overview("client", offline=False, quota=None)
    [card] = [c for c in view.cards if any(row.delivery for row in c.work.local)]
    assert {c.kind for c in card.controls if c.row is not None} == {
        *("merge", "review", "update", "ci", "cleanup", "feedback", "work")
    }


def test_stale_suggestion_cannot_move_a_different_task(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client(project, monkeypatch)
    cli("link", "PAY-142")
    view = cockpit.overview("client", offline=False, quota=None)
    op = cockpit_actions.select(view, select(view, "status", "86Ab"))
    assert op.work.task
    # A task ID is only meaningful in the originating tracker.
    op.work.task = op.work.task.model_copy(
        update={"key": op.work.task.key.model_copy(update={"scope": "another workspace"})}
    )
    write = Mock()
    monkeypatch.setattr(HTTPClient, "put", write)
    with pytest.raises(ValueError, match="Refresh"):
        cockpit_actions.status(view, StatusRequest(id=op.control.id, action="apply"))
    write.assert_not_called()


def test_stale_run_card_never_selects_a_replacement_writer(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    fake_writer(host.root, monkeypatch, "echo first > fix.py\n")
    view = cockpit.overview("client", offline=False, quota=None)
    start = cockpit_actions.select(view, select(view, "start"))
    host.prompt.return_value = False
    assert "declined" in execute(start)
    assert not host.mutations
    host.prompt.return_value = True
    assert execute(start)
    saved = host.saved()
    view = cockpit.overview("client", offline=False, quota=None)
    op = cockpit_actions.select(view, select(view, "task"))
    assert op.control.row is not None
    index = op.control.row
    row = op.work.local[index]
    assert row.delivery
    op.work.local[index] = row.model_copy(
        update={"delivery": row.delivery.model_copy(update={"run_id": "superseded"})}
    )
    fake_writer(host.root, monkeypatch, "touch ../unexpected\n")
    with pytest.raises(ValueError, match="Refresh"):
        cockpit_actions.request(op)
    assert not (saved.checkout.parent / "unexpected").exists()
    assert host.saved() == saved


def test_cancel_launch_prompt_leaves_cockpit_available(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    fake_writer(host.root, monkeypatch, "exit 1\n")
    view = cockpit.overview("client", offline=False, quota=None)
    op = cockpit_actions.select(view, select(view, "start"))
    host.prompt.side_effect = typer.Exit(1)
    assert "Cancelled" in execute(op)
    host.prompt.side_effect = RuntimeError("PRIVATE")
    interrupted = execute(op)
    assert "Interrupted (RuntimeError)" in interrupted and "PRIVATE" not in interrupted
    host.prompt.side_effect = None
    host.prompt.return_value = False
    assert "declined" in execute(op)
    assert not host.mutations


def test_new_daily_exclusion_hides_the_old_start_control_before_preview(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    fake_writer(host.root, monkeypatch, "exit 1\n")
    view = cockpit.overview("client", offline=False, quota=None)
    op = cockpit_actions.select(view, select(view, "start"))
    config = host.root / ".wade.yml"
    config.write_text(config.read_text() + "\nexclude: {tasks: ['42']}\n")
    host.prompt.return_value = False
    with pytest.raises(ValueError, match="Refresh"):
        cockpit_actions.request(op)
    host.prompt.assert_not_called()


def test_changed_tracker_preserves_manual_recovery_without_exposing_the_old_task(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    cli("link", "PAY-142")
    cli("park", "--next", "Inspect the latest edit")
    (project / "team.md").write_text("## #86Ab A different task\n")
    cli("repo", "add", "--provider", "markdown", "--tasks-file", "team.md")
    view = cockpit.overview("client", offline=False, quota=None)
    [card] = [c for c in view.cards if c.work.local]
    assert card.work.task is None and card.work.uncertain
    [resume] = [c for c in card.controls if c.kind == "resume"]
    outcome = cockpit_actions.local_action(cockpit_actions.select(view, Click(id=resume.id)))
    assert outcome and outcome.recovery and outcome.message == "Inspect the latest edit"
    assert (
        outcome.recovery.checkpoint.links.task is None
        and "PAY-142" not in outcome.model_dump_json()
    )
    assert not any(c.kind == "link" for c in card.controls)


def test_alias_moved_to_another_repo_on_the_same_tracker_invalidates_start(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client(project, monkeypatch)
    view = cockpit.overview("client", offline=False, quota=None)
    op = cockpit_actions.select(view, select(view, "start", "86Ab"))
    assert not op.work.local
    other = project.parent / "another"
    git("clone", "-q", "--local", str(project), str(other))
    registry = personal.registry()
    [previous] = registry.projects
    replacement = previous.model_copy(update={"root": other, "common_dir": other / ".git"})
    personal.save_registry(registry.model_copy(update={"projects": (replacement,)}))
    with pytest.raises(ValueError, match="Refresh"):
        cockpit_actions.continuation(op)


def test_merged_work_offers_nothing_until_it_changes_again(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("remote", "add", "origin", test_daily.ORIGIN)
    git("switch", "-qc", "feature/done")
    test_daily.cli("repo", "add", "--as", "client")

    def offered() -> set[str]:
        view = cockpit.overview("client", offline=False, quota=None)
        [card] = [c for c in view.cards if c.work.local]
        return {control.kind for control in card.controls}

    test_daily.github(monkeypatch, [test_daily.pull()])
    assert offered() == {"link", "adopt"}
    merged = {"state": "MERGED", "mergedAt": datetime.now(UTC).isoformat()}
    test_daily.github(monkeypatch, [test_daily.pull(**merged)])
    assert offered() == set()
    (project / "next.py").write_text("more work\n")
    assert offered() == {"link", "adopt"}

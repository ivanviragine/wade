"""Attach from another process's view. The controller remains the only launcher."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from functools import partial
from unittest.mock import Mock, patch

import pytest
from crossby import api

from tests.integration import test_controller, test_delivery_status
from tests.integration.delivery_project import fake_writer, git
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_delivery import Host, invoke
from wade.models.cockpit import Click
from wade.models.run import Run
from wade.services import cockpit, cockpit_actions
from wade.services.cockpit_server import CockpitServer
from wade.services.delivery import controller, flow, preparation, records, terminal
from wade.services.delivery_preview import preview

host = test_delivery_status.host
ADDRESS = "http://127.0.0.1:5123/terminal#private"


def prepare(host: Host, monkeypatch: pytest.MonkeyPatch) -> Run:
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    run = preparation.propose(host.root, preview(host.root, "42"))
    test_controller.ready(run)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    return run


def capabilities(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock]:
    # Patch only the public boundary. Crossby's terminal contract is exercised
    # separately against a real nested PTY and the two installed distributions.
    child = Mock(ticket="private ticket", pid=os.getpid())
    launch = Mock(return_value=nullcontext(child))
    resolve = Mock(return_value=ADDRESS)
    monkeypatch.setattr(api, "open_terminal", launch)
    monkeypatch.setattr(api, "terminal_url", resolve)
    monkeypatch.setattr(api, "pty_supported", lambda: True)
    return launch, resolve


def test_reload_and_exit_never_launch_or_authorize(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = prepare(host, monkeypatch)
    start, lookup = capabilities(monkeypatch)
    resume = Mock(side_effect=AssertionError("Unexpected resume"))
    monkeypatch.setattr(flow, "resume", resume)
    with CockpitServer("client", offline=True, quota=None) as ui, browser(ui) as tab:
        with terminal.launch(run) as child:
            run.writer = child.pid
            records.save(run)
            assert terminal.identity(run)
            assert "private ticket" not in invoke("resume", "42", "--json")
            first_id = terminal.identity(run)
            for _ in range(2):
                view = tab.post("/api/today").raise_for_status()
                assert (
                    "private ticket" not in view.text
                    and ADDRESS not in view.text
                    and "private ticket" not in run.model_dump_json()
                )
                [control] = [button for card in view.json()["cards"] for button in card["controls"]]
                assert control["kind"] == "terminal"
                assert control["id"] == first_id  # A refresh in another tab.
                click = {"id": control["id"]}
                assert tab.post("/api/action", json={**click, "pid": child.pid}).status_code == 400
                assert tab.post("/api/action", json=click).json()["terminal_url"] == ADDRESS
                lookup.assert_called_with("private ticket", pid=child.pid, cwd=run.checkout)
            git(run.checkout, "switch", "-qc", "elsewhere")
            assert tab.post("/api/action", json=click).json()["terminal_url"] is None
            assert lookup.call_count == 2
        assert not terminal.identity(run)
        assert tab.post("/api/action", json=click).json()["terminal_url"] is None
        assert not any(c["controls"] for c in tab.post("/api/today").json()["cards"])
    start.assert_called_once_with(
        [sys.executable, "-I", "-m", "wade.services.delivery.writer", run.id], cwd=run.checkout
    )
    resume.assert_not_called()
    host.prompt.assert_not_called()


def test_exit_waits_for_the_owners_checkpoint(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    run = prepare(host, monkeypatch)
    _, lookup = capabilities(monkeypatch)
    lookup.return_value = None  # PTY exited, owner hasn't finished the attempt yet.
    with terminal.launch(run) as child:
        run.writer = child.pid
        records.save(run)
        session = terminal.identity(run)
        assert session

        def finish(_: float) -> None:
            parked = records.load(run.common, run.id)
            parked.phase = "parked"
            parked.writer = parked.controller = None
            records.save(parked)

        with patch("wade.services.delivery.terminal.time.sleep", side_effect=finish) as wait:
            assert terminal.resolve(run, session) is None
            wait.assert_called_once()
        assert records.load(run.common, run.id).phase == "parked"


def test_stale_tab_cannot_join_a_replacement_writer_on_the_same_run(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = prepare(host, monkeypatch)
    _, lookup = capabilities(monkeypatch)
    with terminal.launch(run) as first:
        run.writer = first.pid
        records.save(run)
        view = cockpit.overview("client", offline=False, quota=None)
        [saved] = [
            cockpit_actions.select(view, Click(id=c.id))
            for card in view.cards
            for c in card.controls
            if c.kind == "terminal"
        ]
    replacement = Mock(pid=os.getpid(), ticket="different ticket")
    monkeypatch.setattr(api, "open_terminal", lambda *a, **kw: nullcontext(replacement))
    monkeypatch.setattr(api, "terminal_url", lookup)
    with pytest.raises(InterruptedError), terminal.launch(run):
        denied = cockpit_actions.local_action(saved)
        assert denied and not denied.terminal_url
        lookup.assert_not_called()
        raise InterruptedError
    assert not terminal.identity(run)


def test_takeover_retires_an_interrupted_ticket(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = prepare(host, monkeypatch)
    # A hard shutdown left the old PID and private file behind.
    run.writer = 1_000_000_000
    run.controller = None
    records.save(run)
    folder = run.common / ".wade/delivery/terminals"
    folder.mkdir()
    ticket = folder / f"{run.id}-{run.writer}.json"
    ticket.write_text("expired")
    other = folder / "unrelated.json"
    other.write_text("other run")
    interrupted = Mock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr(controller.candidate, "inspect", interrupted)
    with pytest.raises(KeyboardInterrupt):
        controller._drive(run, Mock(), resume=True)
    interrupted.assert_called_once()
    assert not ticket.exists()
    assert other.read_text() == "other run"


@pytest.mark.parametrize("unavailable", ["pty", "stdin", "stdout"])
def test_inherited_terminal_when_attachment_is_unavailable(
    host: Host, monkeypatch: pytest.MonkeyPatch, unavailable: str
) -> None:
    run = prepare(host, monkeypatch)
    start, _ = capabilities(monkeypatch)
    monkeypatch.setattr(api, "pty_supported", lambda: unavailable != "pty")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: unavailable != "stdin")
    monkeypatch.setattr(sys.stdout, "isatty", lambda: unavailable != "stdout")
    with patch("subprocess.Popen") as inherited, terminal.launch(run) as child:
        assert child is inherited.return_value
        inherited.assert_called_once_with(
            [sys.executable, "-I", "-m", "wade.services.delivery.writer", run.id], cwd=run.checkout
        )
    start.assert_not_called()


def test_no_second_launch_after_a_terminal_error(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = prepare(host, monkeypatch)
    start, _ = capabilities(monkeypatch)
    start.side_effect = OSError("failure after choosing transport")
    with pytest.raises(OSError, match="transport"), terminal.launch(run):
        pytest.fail("Do not retry through the inherited terminal.")
    start.assert_called_once()
    assert not terminal.identity(run)


def test_interrupted_owner_records_the_exit_after_terminal_teardown(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = prepare(host, monkeypatch)
    start, _ = capabilities(monkeypatch)
    child = Mock(pid=os.getpid(), ticket="one launch")
    child.poll.return_value = None

    @contextmanager
    def owner() -> Iterator[Mock]:
        try:
            yield child
        finally:
            child.poll.return_value = -15

    start.return_value = owner()
    monkeypatch.setattr(controller, "_step", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        controller._serve(run, Mock())
    saved = records.load(run.common, run.id)
    assert saved.writer is None
    assert saved.attempts[-1].finished and saved.attempts[-1].outcome != "running"
    assert not terminal.identity(saved)


def test_installed_crossby_reconnects_a_real_writer(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not api.pty_supported():
        pytest.skip("requires a POSIX pseudo-terminal")

    run = prepare(host, monkeypatch)
    fake_writer(
        run.root,
        monkeypatch,
        'echo "$$" >> launches\nwhile [ ! -f finish ]; do sleep 0.05; done\n',
    )
    # The test runner has no controlling terminal. Crossby still owns a real PTY.
    monkeypatch.setattr(api, "open_terminal", partial(api.open_terminal, mirror=False))
    with terminal.launch(run) as child:
        run.writer = child.pid
        records.save(run)
        session = terminal.identity(run)
        assert session
        url = terminal.resolve(run, session)
        assert url and terminal.resolve(run, session) == url
        (run.checkout / "finish").touch()
        deadline = time.monotonic() + 10
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert child.poll() == 0
    assert len((run.checkout / "launches").read_text().splitlines()) == 1
    assert not terminal.identity(run)

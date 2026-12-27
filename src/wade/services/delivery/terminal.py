"""Associate a live Crossby terminal with one approved writer, never with a task number."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from crossby import api

from wade.git.checkout import snapshot
from wade.models.run import Run
from wade.services import jobs
from wade.services.delivery import records
from wade.services.delivery.records import DeliveryError
from wade.utils import safe_state

_TICKETS = ("delivery", "terminals")


class Writer(Protocol):
    @property
    def pid(self) -> int: ...

    def poll(self) -> int | None: ...


@contextmanager
def _browser(
    command: Sequence[str], cwd: Path, *, can_finish: bool
) -> Iterator[api.TerminalSession]:
    """A job has no terminal of its own. Never start a tool nobody can reach."""
    if not api.pty_supported():
        raise DeliveryError("Browser terminals need macOS or Linux. Continue in a terminal.")
    with (
        api.open_terminal(command, cwd=cwd, mirror=False) as child,
        jobs.terminal(child.ticket, child.pid, cwd, can_finish=can_finish),
    ):
        yield child


def converse(command: Sequence[str], cwd: Path, *, can_finish: bool = True) -> int:
    """Run one tool in the browser until it exits or the developer finishes it."""
    with _browser(command, cwd, can_finish=can_finish) as child:
        while (code := child.poll()) is None:
            if jobs.finishing():
                return 0
            time.sleep(0.2)
        return code


@contextmanager
def launch(run: Run) -> Iterator[Writer]:
    """Only the controller launches. Pick one transport before starting the child."""
    command = [sys.executable, "-I", "-m", "wade.services.delivery.writer", run.id]
    browser = jobs.current() is not None
    if not browser and not (api.pty_supported() and sys.stdin.isatty() and sys.stdout.isatty()):
        writer = subprocess.Popen(command, cwd=run.checkout)
        try:
            yield writer
        finally:
            # On interruption the writer may be waiting in wade submit for the
            # controller to release the run. Reap it without blocking that release.
            if writer.poll() is None:
                threading.Thread(target=writer.wait, daemon=True).start()
        return

    # A missing attachment must not keep a CLI writer from doing its work.
    # Never retry a launch after the terminal API has taken ownership.
    with (
        _browser(command, run.checkout, can_finish=True)
        if browser
        else api.open_terminal(command, cwd=run.checkout)
    ) as child:
        name = f"{run.id}-{child.pid}.json"
        # The job offers its own terminal, only to a page that can approve work.
        stored = not browser and safe_state.atomic_write_state_file(
            run.common, _TICKETS, name, child.ticket.encode(), max_bytes=4096
        )
        try:
            yield child
        finally:
            if stored:
                retire(run, child.pid)


def retire(run: Run, pid: int) -> None:
    """Normal exit and verified takeover retire only the original writer's ticket."""
    safe_state.delete_state_file(run.common, _TICKETS, f"{run.id}-{pid}.json")


def _ticket(run: Run) -> bytes | None:
    if not run.writer or not records.alive(run.writer) or not records.controller_alive(run):
        return None
    return safe_state.read_state_file(
        run.common, _TICKETS, f"{run.id}-{run.writer}.json", max_bytes=4096
    )


def identity(run: Run) -> str | None:
    """A reload can find this launch without persisting any terminal credentials."""
    data = _ticket(run)
    return hashlib.sha256(data).hexdigest() if data else None


def _wait_for_checkpoint(run: Run) -> None:
    # The PTY can announce exit just before the controller's next poll.
    # Only reread this run locally. Never wait on another launch or a slow check.
    deadline = time.monotonic() + 1.5
    owner = run.controller
    while (
        run.phase == "writing"
        and run.controller == owner
        and records.controller_alive(run)
        and time.monotonic() < deadline
    ):
        time.sleep(0.05)
        run = records.load(run.common, run.id)


def resolve(run: Run, expected: str) -> str | None:
    """Recheck the live worker and checkout before revealing a private URL."""
    data = _ticket(run)
    if not data or run.writer is None:
        if not records.alive(run.writer):
            _wait_for_checkpoint(run)
        return None
    if hashlib.sha256(data).hexdigest() != expected:
        return None
    place = snapshot(run.checkout).checkout
    if (
        place.common_dir != run.common
        or place.branch != run.branch
        or place.path != run.checkout
        or place.repository != run.repository
    ):
        return None
    address = api.terminal_url(data.decode(), pid=run.writer, cwd=run.checkout)
    if address is not None:
        return address
    _wait_for_checkpoint(run)
    return None

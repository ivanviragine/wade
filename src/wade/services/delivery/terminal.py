"""Associate a live Crossby terminal with one approved writer, never with a task number."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

from crossby import api

from wade.git.checkout import snapshot
from wade.models.run import Run
from wade.services.delivery import records
from wade.utils import safe_state

_TICKETS = ("delivery", "terminals")


class Writer(Protocol):
    @property
    def pid(self) -> int: ...

    def poll(self) -> int | None: ...


@contextmanager
def launch(run: Run) -> Iterator[Writer]:
    """Only the controller launches. Pick one transport before starting the child."""
    command = [sys.executable, "-I", "-m", "wade.services.delivery.writer", run.id]
    open_terminal = getattr(api, "open_terminal", None)
    supported = getattr(api, "pty_supported", None)
    if not (
        callable(open_terminal)
        and callable(supported)
        and callable(getattr(api, "terminal_url", None))
        and supported()
        and sys.stdin.isatty()
        and sys.stdout.isatty()
    ):
        yield subprocess.Popen(command, cwd=run.checkout)
        return

    # A missing attachment must not keep a CLI writer from doing its work.
    # Never retry a launch after the terminal API has taken ownership.
    with open_terminal(command, cwd=run.checkout) as child:
        name = f"{run.id}-{child.pid}.json"
        stored = safe_state.atomic_write_state_file(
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
    if not run.writer or not records.alive(run.writer) or not records.alive(run.controller):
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
        and records.alive(owner)
        and time.monotonic() < deadline
    ):
        time.sleep(0.05)
        run = records.load(run.common, run.id)


def resolve(run: Run, expected: str) -> str | None:
    """Recheck the live worker and checkout before revealing a private URL."""
    lookup = getattr(api, "terminal_url", None)
    data = _ticket(run)
    if not data:
        if not records.alive(run.writer):
            _wait_for_checkpoint(run)
        return None
    if not callable(lookup) or hashlib.sha256(data).hexdigest() != expected:
        return None
    place = snapshot(run.checkout).checkout
    if (
        place.common_dir != run.common
        or place.branch != run.branch
        or place.path != run.checkout
        or place.repository != run.repository
    ):
        return None
    address = lookup(data.decode(), pid=run.writer, cwd=run.checkout)
    if isinstance(address, str):
        return address
    _wait_for_checkpoint(run)
    return None

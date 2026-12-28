"""Unwind a tool's parent process when its terminal closes."""

from __future__ import annotations

import signal
import subprocess
import sys
import time


def leave_on_hangup() -> None:
    """Without this the parent dies first and a tool that ignores a hangup survives it."""

    def leave(number: int, _: object) -> None:
        for name in signals:
            # Not SIG_IGN, which the next child process would inherit.
            signal.signal(name, lambda *_: None)
        raise SystemExit(128 + number)

    signals = [signal.SIGTERM]
    if hangup := getattr(signal, "SIGHUP", None):
        signals.append(hangup)
    for name in signals:
        signal.signal(name, leave)


def terminate_on_hangup(command: list[str]) -> int:
    """For a tool that cleans up when asked to terminate, but dies at once on a hangup."""
    closing = False

    def close(*_: object) -> None:
        nonlocal closing
        closing = True

    for name in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(name, close)
    signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C reaches the tool directly.
    child = subprocess.Popen(
        command, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)
    )
    while child.poll() is None:
        if closing:
            child.terminate()
            try:
                return child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                return child.wait()
        time.sleep(0.1)
    return child.returncode


if __name__ == "__main__":
    sys.exit(terminate_on_hangup(sys.argv[1:]))

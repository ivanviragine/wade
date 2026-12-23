"""Unwind a tool's parent process when its terminal closes."""

from __future__ import annotations

import signal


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

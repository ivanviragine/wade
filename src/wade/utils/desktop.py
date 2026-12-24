"""Show a notification on this computer. Best effort, and never a reason to fail."""

from __future__ import annotations

import shutil
import subprocess
import sys

from wade.utils.process import CommandError, run

# The text arrives as arguments, so nothing in it can become part of the script.
_MAC = (
    "on run argv",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)


def _command(title: str, body: str) -> list[str] | None:
    if sys.platform == "darwin":
        return ["osascript", *(part for line in _MAC for part in ("-e", line)), title, body]
    if shutil.which("notify-send"):
        return ["notify-send", "--app-name=WADE", "--", title, body]
    return None


def supported() -> bool:
    return _command("", "") is not None


def notify(title: str, body: str) -> bool:
    command = _command(title, body)
    if not command:
        return False
    try:
        run(command, timeout=10)
    except (CommandError, OSError, subprocess.TimeoutExpired):
        return False
    return True

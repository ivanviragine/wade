"""When a program last wrote to its terminal. Only the time, never the text."""

from __future__ import annotations

import stat
import subprocess
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=64)
def _device(pid: int, session: str) -> Path:
    """`session` tells a reused process ID apart. A failure is not remembered."""
    found = subprocess.run(
        ["ps", "-o", "tty=", "-p", str(pid)], capture_output=True, text=True, timeout=5
    ).stdout.strip()
    device = Path("/dev") / found
    if not found or "?" in found or not stat.S_ISCHR(device.stat().st_mode):
        raise OSError("This program has no terminal.")
    return device


def last_output(pid: int, session: str) -> datetime | None:
    """The system updates this time with each write. Linux rounds it to a few seconds."""
    try:
        return datetime.fromtimestamp(_device(pid, session).stat().st_mtime, UTC)
    except (OSError, subprocess.SubprocessError):
        return None

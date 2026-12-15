"""Collect a developer decision only through a supported interactive channel."""

from __future__ import annotations

import sys

from crossby.api import under_agent

from wade.ui import prompts


class NeedsTerminalError(ValueError):
    """The caller can show the preview but cannot authorize it."""


def confirm_action(question: str, continuation: str) -> bool:
    if under_agent() or not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise NeedsTerminalError(f"Review and confirm in a separate terminal with {continuation}.")
    return prompts.confirm(question, default=False)

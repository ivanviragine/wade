"""Collect a developer decision only through a supported interactive channel."""

from __future__ import annotations

import sys

from crossby.api import under_agent

from wade.ui import prompts


class NeedsTerminalError(ValueError):
    """The caller can show the preview but cannot authorize it."""


def can_confirm() -> bool:
    """A real terminal, or a browser job that a developer's own server started."""
    if under_agent():
        return False
    return prompts.remote() or (sys.stdin.isatty() and sys.stdout.isatty())


def confirm_action(question: str, continuation: str, plain: str = "") -> bool:
    """Ask with the exact targets. The page leads with `plain` and folds them under it.

    `plain` still names everything that would change someone's mind.
    """
    if not can_confirm():
        raise NeedsTerminalError(f"Review and confirm in a separate terminal with {continuation}.")
    if plain and prompts.remote():
        return prompts.confirm(plain, default=False, details=question)
    return prompts.confirm(question, default=False)

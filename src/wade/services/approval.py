"""Collect one explicit decision in the page, terminal or calling conversation."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from wade.ui import prompts
from wade.ui.console import literal


class NeedsTerminalError(ValueError):
    """The operation needs an explicit answer."""


def can_confirm() -> bool:
    return (
        prompts.remote()
        or bool(os.environ.get("WADE_DECISION"))
        or (sys.stdin.isatty() and sys.stdout.isatty())
    )


def _key(question: str, continuation: str) -> str:
    operation = f"{Path.cwd()}\0{question}\0{continuation}"
    return hashlib.sha256(operation.encode()).hexdigest()[:20]


def pending(question: str, continuation: str) -> str:
    key = _key(question, continuation)
    command = (
        continuation
        if continuation.replace("\n", "").isprintable()
        else "<repeat the same command>"
    )
    shown = "\n".join(literal(line) for line in question.split("\n"))
    return (
        shown + "\nAfter approval, run "
        f"WADE_DECISION={key}.yes {command}\nUse .no instead to decline."
    )


def _answer(question: str, continuation: str, choices: list[str]) -> int | None:
    if prompts.remote():
        return None
    given = os.environ.pop("WADE_DECISION", "")
    if not given:
        return None
    key = _key(question, continuation)
    for index, value in enumerate(choices):
        if given == f"{key}.{value}":
            return index
    return None


def confirm_action(question: str, continuation: str, plain: str = "") -> bool:
    """The page leads with the plain question and folds details under it."""
    if (answer := _answer(question, continuation, ["no", "yes"])) is not None:
        return bool(answer)
    if not can_confirm():
        raise NeedsTerminalError(pending(question, continuation))
    if plain and prompts.remote():
        return prompts.confirm(plain, default=False, details=question)
    return prompts.confirm(question, default=False)


def choose(question: str, choices: list[str], continuation: str) -> int:
    details = "\n".join([question, *(f"{i}. {s}" for i, s in enumerate(choices))])
    if (index := _answer(details, continuation, [str(i) for i in range(len(choices))])) is not None:
        return index
    if not can_confirm():
        key = _key(details, continuation)
        raise NeedsTerminalError(
            f"{details}\nRun WADE_DECISION={key}.NUMBER {continuation} with your choice."
        )
    return prompts.select(question, choices)

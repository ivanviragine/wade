"""Collect one explicit decision in the page, terminal or calling conversation."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from secrets import token_hex

from wade.ui import prompts
from wade.ui.console import literal
from wade.utils import safe_state


class NeedsTerminalError(ValueError):
    """The operation needs an explicit answer."""


def can_confirm() -> bool:
    return (
        prompts.remote()
        or bool(os.environ.get("WADE_DECISION"))
        or (sys.stdin.isatty() and sys.stdout.isatty())
    )


_DECISIONS = ("personal", "decisions")


def bound(question: str, *material: object) -> str:
    """Bind details shown in a separate preview to the repeated CLI command."""
    if prompts.remote() or (
        sys.stdin.isatty() and sys.stdout.isatty() and not os.getenv("WADE_DECISION")
    ):
        return question
    digest = hashlib.sha256(repr(material).encode()).hexdigest()[:20]
    return f"{question} (preview {digest})"


def _operation(question: str, continuation: str) -> str:
    operation = f"{Path.cwd()}\0{question}\0{continuation}"
    return hashlib.sha256(operation.encode()).hexdigest()


def _key(question: str, continuation: str) -> str:
    # The same outstanding question keeps one answer across CLI invocations.
    home = Path.home()
    name = _operation(question, continuation)
    with safe_state.hold_state_file(home, _DECISIONS, "lock"):
        if key := safe_state.read_state_file(home, _DECISIONS, name):
            return key.decode()
        value = token_hex(12)
        if not safe_state.atomic_write_state_file(home, _DECISIONS, name, value.encode()):
            raise NeedsTerminalError("Cannot save the pending decision in ~/.wade.")
        return value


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
    home = Path.home()
    name = _operation(question, continuation)
    with safe_state.hold_state_file(home, _DECISIONS, "lock"):
        key = safe_state.read_state_file(home, _DECISIONS, name)
        if key:
            for index, value in enumerate(choices):
                if given == f"{key.decode()}.{value}" and safe_state.delete_state_file(
                    home, _DECISIONS, name
                ):
                    return index
    return None


def _retire(question: str, continuation: str) -> None:
    home, name = Path.home(), _operation(question, continuation)
    if safe_state.read_state_file(home, _DECISIONS, name):
        with safe_state.hold_state_file(home, _DECISIONS, "lock"):
            safe_state.delete_state_file(home, _DECISIONS, name)


def confirm_action(question: str, continuation: str, plain: str = "") -> bool:
    """The page leads with the plain question and folds details under it."""
    if (answer := _answer(question, continuation, ["no", "yes"])) is not None:
        return bool(answer)
    if not can_confirm():
        raise NeedsTerminalError(pending(question, continuation))
    if plain and prompts.remote():
        accepted = prompts.confirm(plain, default=False, details=question)
    else:
        accepted = prompts.confirm(question, default=False)
    _retire(question, continuation)
    return accepted


def choose(question: str, choices: list[str], continuation: str) -> int:
    details = "\n".join([question, *(f"{i}. {s}" for i, s in enumerate(choices))])
    if (index := _answer(details, continuation, [str(i) for i in range(len(choices))])) is not None:
        return index
    if not can_confirm():
        key = _key(details, continuation)
        raise NeedsTerminalError(
            f"{details}\nRun WADE_DECISION={key}.NUMBER {continuation} with your choice."
        )
    selected = prompts.select(question, choices)
    _retire(details, continuation)
    return selected

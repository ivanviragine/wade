"""One stage of a delivery, as the page shows it."""

from __future__ import annotations

from typing import Literal

from wade.models.recipe import Settings

StepState = Literal["done", "active", "waiting", "failed", "next"]


class Step(Settings):
    """Names, counts and configured commands only. Never prompts, findings or output."""

    label: str
    state: StepState
    detail: str = ""
    lines: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()  # Who does it, by tool ID.

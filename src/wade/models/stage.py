"""The stages of one run, in the order WADE runs them, with who does each one."""

from __future__ import annotations

from typing import Literal

from wade.models.recipe import Settings

StageKey = Literal[
    "prepare",
    "plan",
    "plan_review",
    "test_first",
    "compare",
    "write",
    "checks",
    "implementation_review",
    "docs",
    "publish",
    "pr_review",
    "merge",
]


class Route(Settings):
    """Where work goes when a stage does not simply pass."""

    when: str
    then: str
    to: StageKey | None = None  # The stage that takes over, usually an earlier one.


class WorkflowStage(Settings):
    key: StageKey
    label: str
    state: Literal["runs", "optional", "skipped", "unknown"]
    tools: tuple[str, ...] = ()  # Who does it, by tool or runner ID.
    note: str = ""  # The model, profile or place, short enough for a node.
    limit: str = ""
    detail: str = ""  # The full line, in the words of the CLI preview.
    lines: tuple[str, ...] = ()
    fixed: bool = False  # Part of every delivery. No recipe can remove it.
    required: bool = False  # The project demands it from every recipe.
    routes: tuple[Route, ...] = ()

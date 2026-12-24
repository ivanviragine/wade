"""One recipe drawn as the stages WADE runs, before any task starts."""

from __future__ import annotations

from typing import Literal

from wade.models.cockpit_settings import PlanState
from wade.models.job import Fact
from wade.models.recipe import Recipe, Settings
from wade.models.task import Complexity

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


class WorkflowStage(Settings):
    key: StageKey
    label: str
    state: Literal["runs", "optional", "skipped", "unknown"]
    detail: str = ""
    lines: tuple[str, ...] = ()
    fixed: bool = False  # Part of every delivery. No recipe can remove it.
    required: bool = False  # The project demands it from every recipe.
    routes: tuple[Route, ...] = ()


class RecipeView(Settings):
    """`problem` replaces the details, never the stages. They are where to fix it."""

    problem: str = ""
    stages: tuple[WorkflowStage, ...]


class RecipeCopy(Settings):
    settings: Recipe


class TaskTrial(Settings):
    """One task under a draft recipe, in the words of the CLI's own preview."""

    task: str
    complexity: Complexity | None
    plan: PlanState
    facts: tuple[Fact, ...]
    base: str
    command: str

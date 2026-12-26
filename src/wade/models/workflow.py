"""One recipe drawn as the stages WADE runs, before any task starts."""

from __future__ import annotations

from wade.models.cockpit_settings import PlanState
from wade.models.job import Fact
from wade.models.recipe import Recipe, Settings
from wade.models.stage import WorkflowStage
from wade.models.task import Complexity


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
    stages: tuple[WorkflowStage, ...]
    base: str
    command: str | None  # Unset when the draft changes what the preview may read.

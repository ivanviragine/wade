"""One recipe drawn as the stages WADE runs, before any task starts."""

from __future__ import annotations

from wade.models.cockpit_settings import PlanState
from wade.models.job import Fact
from wade.models.recipe import Recipe, Settings
from wade.models.stage import WorkflowStage
from wade.models.task import Complexity


class RecipeView(Settings):
    """Keep the stages available alongside a problem so it can be fixed in place."""

    problem: str = ""
    needs_pr_review: bool = False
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

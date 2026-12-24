"""Show a draft recipe before it is saved. The engine's own resolver answers every question."""

from __future__ import annotations

import shlex
from pathlib import Path

from wade.config.loader import ConfigError
from wade.config.recipes import copy_recipe, resolve_recipe
from wade.git.checkout import checkout_locations
from wade.models.cockpit_settings import CopyRecipe, Draft, DrawRecipe, PlanState, TryTask
from wade.models.job import Fact
from wade.models.preferences import Edit
from wade.models.recipe import DeliveryConfig
from wade.models.workflow import RecipeCopy, RecipeView, TaskTrial
from wade.services import associations, delivery_preview, personal, preferences
from wade.services.delivery import summary, workflow


def _settings(root: Path, request: Draft) -> DeliveryConfig:
    return preferences.draft(root, Edit(revision=request.revision, patch=request.patch))


def _draw(root: Path, request: DrawRecipe) -> RecipeView:
    config = _settings(root, request)
    try:
        recipe = resolve_recipe(
            config,
            None,
            explicit=request.recipe,
            has_plan=request.plan == "accepted",
            use_brief=request.plan == "brief",
            estimate=request.complexity,
        )
    except ConfigError as exc:
        # Keep the stages within reach. One of them holds the setting to correct.
        stages = workflow.outline(config.project.required_reviews)
        return RecipeView(problem=str(exc), stages=stages)
    return RecipeView(stages=workflow.draw(config, recipe))


def respond(root: Path, request: DrawRecipe | CopyRecipe) -> RecipeView | RecipeCopy:
    if isinstance(request, CopyRecipe):
        return RecipeCopy(settings=copy_recipe(_settings(root, request), request.source))
    return _draw(root, request)


def try_task(root: Path, request: TryTask) -> TaskTrial:
    """Read one task and its saved plan the way `wade implement --preview` does."""
    preview = delivery_preview.preview(
        root,
        request.task.strip(),
        recipe=request.recipe,
        use_brief=request.use_brief,
        draft=_settings(root, request),
    )
    _, common = checkout_locations(root)
    project = personal.registration(common)
    # Filters in this checkout may not have reached the base branch yet.
    rules = personal.project_exclusions(root, project.exclude if project else None)
    if not associations.permitted(preview, rules):
        raise ConfigError("This task is excluded.")
    recipe = preview.recipe
    plan: PlanState = "accepted" if preview.plan else "brief" if request.use_brief else "new"
    label = preview.custom_id or preview.key.task_id
    args = ["wade", "implement", "--preview", "--recipe", recipe.name]
    if request.use_brief:
        args.append("--use-brief")
    return TaskTrial(
        task=f"{label} · {preview.task.title}",
        complexity=recipe.complexity,
        plan=plan,
        facts=tuple(
            Fact(label="Rules", value="your unsaved settings") if fact.label == "Rules" else fact
            for fact in summary.facts(preview)
        ),
        base=preview.target.base,
        command=shlex.join([*args, "--", preview.key.task_id]),
    )

"""Show a draft recipe before it is saved. The engine's own resolver answers every question."""

from __future__ import annotations

import shlex
from pathlib import Path

from wade.config.loader import ConfigError
from wade.config.recipes import copy_recipe, resolve_recipe
from wade.models.cockpit_settings import CopyRecipe, Draft, DrawRecipe, PlanState, TryTask
from wade.models.job import Fact
from wade.models.preferences import Edit
from wade.models.recipe import DeliveryConfig, Preview
from wade.models.workflow import RecipeCopy, RecipeView, TaskTrial
from wade.services import delivery_preview, personal, preferences
from wade.services.delivery import summary, workflow


def _settings(root: Path, request: Draft) -> DeliveryConfig:
    return preferences.draft(root, Edit(revision=request.revision, patch=request.patch))


def _draw(root: Path, request: DrawRecipe) -> RecipeView:
    """Keep the stages within reach of a draft that cannot run. One of them may hold the mistake."""
    required: tuple[str, ...] = ()
    try:
        config = _settings(root, request)
        required = config.project.required_reviews
        recipe = resolve_recipe(
            config,
            None,
            explicit=request.recipe,
            has_plan=request.plan == "accepted",
            use_brief=request.plan == "brief",
            estimate=request.complexity,
        )
    except ConfigError as exc:
        return RecipeView(problem=str(exc)[:1200], stages=workflow.outline(required))
    return RecipeView(stages=workflow.draw(config, recipe))


def respond(root: Path, request: DrawRecipe | CopyRecipe) -> RecipeView | RecipeCopy:
    if isinstance(request, CopyRecipe):
        return RecipeCopy(settings=copy_recipe(_settings(root, request), request.source))
    return _draw(root, request)


def _read(root: Path, request: TryTask, draft: DeliveryConfig) -> Preview:
    # Filters in this checkout may not have reached the base branch yet.
    extra = personal.project_exclusions(root)
    task = request.task.strip()
    if task in extra.tasks:
        raise ConfigError("This task is excluded.")
    try:
        return delivery_preview.preview(
            root,
            task,
            recipe=request.recipe,
            use_brief=request.use_brief,
            draft=draft,
            extra=extra,
        )
    except ValueError as exc:
        # A plain ValueError explains itself. Its subclasses can carry a provider's payload.
        if type(exc) is not ValueError:
            raise
        raise ConfigError(str(exc)) from None


def try_task(root: Path, request: TryTask) -> TaskTrial:
    """Read one task and its saved plan the way `wade implement --preview` does."""
    draft = _settings(root, request)
    preview = _read(root, request, draft)
    recipe, target = preview.recipe, preview.target
    plan: PlanState = "accepted" if preview.plan else "brief" if request.use_brief else "new"
    label = preview.custom_id or preview.key.task_id
    args = ["wade", "implement", "--preview", "--base", target.base, "--recipe", recipe.name]
    if request.use_brief:
        args.append("--use-brief")
    # The same ID can be another task once these settings name another tracker.
    same = draft.provider == target.config.provider
    return TaskTrial(
        task=f"{label} · {preview.task.title}",
        complexity=recipe.complexity,
        plan=plan,
        facts=tuple(
            Fact(label="Rules", value="your unsaved settings") if fact.label == "Rules" else fact
            for fact in summary.facts(preview)
        ),
        base=target.base,
        command=shlex.join([*args, "--", preview.key.task_id]) if same else None,
    )

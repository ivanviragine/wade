"""Show a draft recipe before it is saved. The engine's own resolver answers every question."""

from __future__ import annotations

import shlex
from pathlib import Path

from wade.config.loader import ConfigError
from wade.config.recipes import copy_recipe, diagram_recipe
from wade.git.checkout import checkout_locations
from wade.git.delivery import MissingBaseError
from wade.models.cockpit_settings import CopyRecipe, Draft, DrawRecipe, PlanState, TryTask
from wade.models.job import Fact
from wade.models.preferences import Edit
from wade.models.recipe import DeliveryConfig, Preview
from wade.models.workflow import RecipeCopy, RecipeView, TaskTrial
from wade.providers.clickup import MissingClickUpTokenError
from wade.services import delivery_preview, personal, preferences, project_tasks
from wade.services.continuity import ContinuityError
from wade.services.delivery import summary, workflow
from wade.utils.task_identity import TaskIdentityError


def _settings(root: Path, request: Draft) -> DeliveryConfig:
    patch = request.patch
    if isinstance(request, (DrawRecipe, CopyRecipe)):
        # No tracker participates in a diagram or a copy. An unfinished connection
        # still has to pass validation for a real task preview and when saving.
        patch = {key: value for key, value in patch.items() if key != "provider"}
    return preferences.draft(root, Edit(revision=request.revision, patch=patch))


def _draw(root: Path, request: DrawRecipe) -> RecipeView:
    """Keep the stages within reach of a draft that cannot run. One of them may hold the mistake."""
    required: tuple[str, ...] = ()
    try:
        config = _settings(root, request)
        required = config.project.required_reviews
        recipe, problem = diagram_recipe(
            config,
            request.recipe,
            has_plan=request.plan == "accepted",
            use_brief=request.plan == "brief",
            estimate=request.complexity,
        )
    except ConfigError as exc:
        return RecipeView(problem=str(exc)[:1200], stages=workflow.outline(required))
    return RecipeView(
        problem=problem, needs_pr_review=bool(problem), stages=workflow.draw(config, recipe)
    )


def respond(root: Path, request: DrawRecipe | CopyRecipe) -> RecipeView | RecipeCopy:
    if isinstance(request, CopyRecipe):
        return RecipeCopy(settings=copy_recipe(_settings(root, request), request.source))
    return _draw(root, request)


# These explain themselves. Other errors can carry output from Git or a provider's payload.
_EXPLAINED = (ContinuityError, MissingBaseError, MissingClickUpTokenError, TaskIdentityError)


def _task_list(root: Path) -> project_tasks.Project:
    """The tracker and filters behind the task list on this page."""
    _, common = checkout_locations(root)
    registered = personal.registration(common)
    extra = personal.exclusions(registered) if registered else personal.project_exclusions(root)
    return project_tasks.project(root, extra=extra)


def _check_current(root: Path, request: TryTask, source: project_tasks.Project) -> None:
    """A tracker can take minutes. A filter added since the question applies to the answer."""
    preferences.validate_revision(root, request.revision)
    now = _task_list(root)
    if (now.rules, now.config.provider) != (source.rules, source.config.provider):
        raise ConfigError("The task list changed. Preview the task again.")


def _read(
    root: Path, request: TryTask, draft: DeliveryConfig, source: project_tasks.Project
) -> Preview:
    task = request.task.strip()
    if task in source.rules.tasks:
        raise ConfigError("This task is excluded.")
    try:
        found = delivery_preview.preview(
            root,
            task,
            recipe=request.recipe,
            use_brief=request.use_brief,
            draft=draft,
            extra=source.rules,
            listed=source.config.provider,
        )
    except Exception:
        _check_current(root, request, source)  # A refusal can quote the requirements.
        raise
    _check_current(root, request, source)
    return found


def _repeatable(draft: DeliveryConfig, preview: Preview, source: project_tasks.Project) -> bool:
    """Whether the CLI could read the same things once the draft is published."""
    approved = preview.target.config
    if any(getattr(draft, name) != getattr(approved, name) for name in delivery_preview.APPROVED):
        return False
    later = personal.delivery_rules(source.checkout.common_dir, draft.exclude)
    return all(set(values) <= set(getattr(later, name)) for name, values in source.rules)


def try_task(root: Path, request: TryTask) -> TaskTrial:
    """Read one task and its saved plan the way `wade implement --preview` does."""
    draft = _settings(root, request)
    try:
        source = _task_list(root)
        preview = _read(root, request, draft, source)
    except _EXPLAINED as exc:
        raise ConfigError(str(exc)) from None
    except ValueError as exc:
        if type(exc) is not ValueError:
            raise
        raise ConfigError(str(exc)) from None
    recipe, target = preview.recipe, preview.target
    plan: PlanState = "accepted" if preview.plan else "brief" if request.use_brief else "new"
    label = preview.custom_id or preview.key.task_id
    args = ["wade", "implement", "--preview", "--base", target.base, "--recipe", recipe.name]
    if request.use_brief:
        args.append("--use-brief")
    args += ["--", preview.key.task_id]
    command = shlex.join(["cd", "--", str(root)]) + " && " + shlex.join(args)
    return TaskTrial(
        task=f"{label} · {preview.task.title}",
        complexity=recipe.complexity,
        plan=plan,
        facts=tuple(
            Fact(label="Rules", value="your unsaved settings") if fact.label == "Rules" else fact
            for fact in summary.facts(preview)
        ),
        stages=workflow.draw(target.config, recipe),
        base=target.base,
        command=command if _repeatable(draft, preview, source) else None,
    )

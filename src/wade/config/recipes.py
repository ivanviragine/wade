"""Read the project contract and resolve a recipe without I/O or model calls."""

from __future__ import annotations

from typing import Any, Literal

import yaml
from crossby.models.ai import AIToolID
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.status import validate_rules
from wade.models.published import TRIGGERS
from wade.models.recipe import (
    DeliveryConfig,
    ModelChoice,
    Participant,
    Recipe,
    Recipes,
    ResolvedRecipe,
    Review,
    ReviewChoice,
    Runner,
    Stage,
)
from wade.models.task import (
    Complexity,
    Task,
    parse_complexity_from_body,
    parse_complexity_from_labels,
)
from wade.utils.gitref import is_valid_git_ref

DEFAULTS = {
    Complexity.EASY: "quick-fix",
    Complexity.MEDIUM: "feature",
    Complexity.COMPLEX: "rigorous",
    Complexity.VERY_COMPLEX: "rigorous",
}
_BUILTINS = {
    "quick-fix": Recipe(planning="direct", implementation_review=Review(max_rounds=1)),
    "feature": Recipe(planning="if_missing", implementation_review=Review(max_rounds=2)),
    "rigorous": Recipe(
        planning="if_missing",
        plan_review=Review(max_rounds=3),
        implementation_review=Review(max_rounds=3),
    ),
    "pr-only": Recipe(planning="direct", implementation_review=False),
}
_RUNNERS: dict[Stage, tuple[Runner, ...]] = {
    "plan_review": ("wade", "comitia"),
    "implementation_review": ("wade", "magoo"),
    "pr_review": ("github", "magoo"),
}


class _ProjectLoader(yaml.SafeLoader):
    """A repeated key could silently erase a required check."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        result = super().construct_mapping(node, deep=deep)
        if len(result) != len(node.value):
            raise ConfigError("Duplicate project setting. Keep one entry for each key.")
        return result


def settings_document(content: bytes) -> dict[str, Any]:
    """Check the file format without adopting any of its delivery rules."""
    try:
        raw = yaml.load(content.decode("utf-8"), Loader=_ProjectLoader)
        if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 3:
            raise ConfigError(
                "WADE v2 requires version: 3. Preserve the old .wade.yml separately and "
                "run wade init for a fresh setup."
            )
        return raw
    except (yaml.YAMLError, UnicodeError, RecursionError):
        raise ConfigError("Cannot read .wade.yml as UTF-8 YAML. Check the file.") from None


def parse_settings(content: bytes) -> DeliveryConfig:
    raw = settings_document(content)
    try:
        if "github_projects" in raw and not isinstance(raw["github_projects"], dict):
            raise ConfigError("Supply a mapping for github_projects or omit that section.")
        config = DeliveryConfig.model_validate(raw)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(map(str, error['loc']))} — {error['msg']}"
            for error in exc.errors(include_input=False)
        ]
        raise ConfigError("Invalid .wade.yml\n" + "\n".join(problems)) from None

    try:
        validate_rules(config.provider)
    except ValueError as exc:
        raise ConfigError(f"Invalid provider.status_rules. {exc}") from None
    if config.project.base_branch is not None and not is_valid_git_ref(config.project.base_branch):
        raise ConfigError("Invalid project.base_branch. Provide a branch name such as feature/api.")
    recipes = config.recipes
    shortcut = recipes.definitions.get("pr-only")
    if shortcut and (
        shortcut.planning == "if_missing"
        or shortcut.planner
        or shortcut.plan_review
        or shortcut.implementation_review
    ):
        raise ConfigError(
            "pr-only skips planning and internal reviews. Use a different recipe name "
            "to configure those stages."
        )
    for name in recipes.by_complexity.values():
        if name not in _BUILTINS and name not in recipes.definitions:
            raise ConfigError(f"No definition for recipe {name!r}.")
    for name in {*_BUILTINS, *recipes.definitions}:
        for stage in _RUNNERS:
            _review(config, name, stage)
    return config


def _review(config: DeliveryConfig, name: str, stage: Stage) -> Review | None:
    """Keep each stage independent. Switching runners drops that runner's options."""
    builtin = _BUILTINS.get(name, _BUILTINS["feature"])
    named = config.recipes.definitions.get(name, Recipe())
    allowed = _RUNNERS[stage]
    review: Review | None = Review(runner=allowed[0], max_rounds=1)
    for layer in (builtin, config.recipes.defaults, named):
        override: Review | bool | None = getattr(layer, stage)
        if override is None:
            continue
        if not isinstance(override, Review):
            review = None
            continue
        current = review or Review(runner=allowed[0], max_rounds=1)
        if override.runner and override.runner != current.runner:
            current = Review(max_rounds=current.max_rounds)
        review = current.model_copy(update=override.model_dump(exclude_none=True))
    if review is None:
        return None
    if review.runner not in allowed:
        raise ConfigError(f"{name}.{stage} requires {' or '.join(allowed)}.")
    if review.runner != "github" and (review.bots or review.reviewers):
        raise ConfigError(f"{name}.{stage} needs the github runner to request reviewers or bots.")
    if review.bots:
        manual = set(review.bots) - set(config.project.automatic_bots)
        if unknown := manual.difference(TRIGGERS):
            raise ConfigError(
                f"Unknown review bot {sorted(unknown)[0]!r}. For an installed bot that "
                "reviews every push, also name it in project.automatic_bots."
            )
    if review.tool and review.runner != "wade":
        raise ConfigError(f"{name}.{stage} can select a tool only with runner: wade.")
    if review.profile and review.runner not in ("comitia", "magoo"):
        raise ConfigError(f"{name}.{stage} profiles belong to Comitia or Magoo.")
    return review


def recipe_defaults() -> Recipes:
    """Built-in choices for the editor, before any project overrides."""
    return Recipes(by_complexity=DEFAULTS, definitions=_BUILTINS)


def recipe_names(config: DeliveryConfig) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*_BUILTINS, *config.recipes.definitions)))


def copy_recipe(config: DeliveryConfig, source: str) -> Recipe:
    """Settings that make a new name behave like `source`.

    A new name starts from feature, so write down where another built-in differs.
    Whatever the source inherits from the shared defaults keeps following them. A copy of
    pr-only always says what it skips, since only that name is exempt from the defaults.
    A shared default that hides a built-in difference also hides it from the copy.
    """
    if source not in recipe_names(config):
        raise ConfigError(f"Unknown recipe {source!r}. Check recipes.definitions or use feature.")
    feature = _BUILTINS["feature"]
    named, defaults = config.recipes.definitions.get(source, Recipe()), config.recipes.defaults
    # The same settings under a name that WADE does not know.
    plain = config.model_copy(
        update={"recipes": Recipes(defaults=defaults, definitions={"copy": named})}
    )
    only_pr = source == "pr-only"  # Never plans or reviews before publishing.
    changes: dict[str, object] = {}
    given = named.planning or defaults.planning
    planning = "direct" if only_pr else given or _BUILTINS.get(source, feature).planning
    if only_pr or planning != (given or feature.planning):
        changes["planning"] = planning
    for stage in _RUNNERS:
        skipped = only_pr and stage == "implementation_review"
        wanted = None if skipped else _review(config, source, stage)
        if not skipped and wanted == _review(plain, "copy", stage):
            continue
        own = getattr(named, stage) or Review()
        changes[stage] = (
            own.model_copy(update={"max_rounds": wanted.max_rounds}) if wanted else False
        )
    return named.model_copy(update=changes)


def _pr_problem(config: DeliveryConfig, name: str, review: Review | None) -> str:
    if review and (review.runner == "magoo" or review.bots or review.reviewers):
        return ""
    required = config.project.required_reviews
    message = (
        f"{name} requires PR review. In Settings → Recipes → Edit recipe, open Shared "
        "defaults → PR review or the recipe PR review stage. Name a PR reviewer or bot, "
        "or select Magoo. Automatic bots alone do not select a reviewer."
    )
    if (
        "pr_review" in required
        and name != "pr-only"
        and _review(config, name, "implementation_review")
    ):
        return message + " Or turn off PR review in Repository → Review requirements."
    return message


def validate_review_requirements(config: DeliveryConfig) -> None:
    """Check the automatic choices without requiring a particular task or plan."""
    required = config.project.required_reviews
    names = dict.fromkeys(
        config.recipes.by_complexity.get(tier, name) for tier, name in DEFAULTS.items()
    )
    for name in names:
        implementation = (
            None if name == "pr-only" else _review(config, name, "implementation_review")
        )
        if not implementation and "implementation_review" in required:
            hint = (
                "Choose a recipe with implementation review."
                if name == "pr-only"
                else "Enable it in Recipes."
            )
            raise ConfigError(f"{name} cannot skip implementation_review. {hint}")
        if "pr_review" in required and (
            problem := _pr_problem(config, name, _review(config, name, "pr_review"))
        ):
            raise ConfigError(problem)


def resolve_recipe(
    config: DeliveryConfig,
    task: Task | None,
    *,
    explicit: str | None = None,
    has_plan: bool = False,
    use_brief: bool = False,
    plan_requested: bool = False,
    estimate: Complexity | None = None,
) -> ResolvedRecipe:
    recipe, problem = _resolve(
        config,
        task,
        explicit=explicit,
        has_plan=has_plan,
        use_brief=use_brief,
        plan_requested=plan_requested,
        estimate=estimate,
    )
    if problem:
        raise ConfigError(problem)
    return recipe


def diagram_recipe(
    config: DeliveryConfig,
    name: str,
    *,
    has_plan: bool,
    use_brief: bool,
    estimate: Complexity | None,
) -> tuple[ResolvedRecipe, str]:
    """Keep a required, unassigned review in the diagram. Only resolve_recipe permits a launch."""
    return _resolve(
        config, None, explicit=name, has_plan=has_plan, use_brief=use_brief, estimate=estimate
    )


def _resolve(
    config: DeliveryConfig,
    task: Task | None,
    *,
    explicit: str | None = None,
    has_plan: bool = False,
    use_brief: bool = False,
    plan_requested: bool = False,
    estimate: Complexity | None = None,
) -> tuple[ResolvedRecipe, str]:
    complexity = (
        (
            parse_complexity_from_labels(task.labels)
            or parse_complexity_from_body(task.body)
            or task.complexity
        )
        if task
        else None
    ) or estimate
    recipes = config.recipes
    if explicit is not None:
        name, reason = explicit, "--recipe"
    elif complexity and complexity in recipes.by_complexity:
        name, reason = recipes.by_complexity[complexity], "recipes.by_complexity"
    else:
        name = DEFAULTS.get(complexity or Complexity.MEDIUM, "feature")
        reason = "built-in mapping" if complexity else "no complexity specified"
    if name not in _BUILTINS and name not in recipes.definitions:
        raise ConfigError(f"Unknown recipe {name!r}. Check recipes.definitions or use feature.")
    builtin = _BUILTINS.get(name, _BUILTINS["feature"])
    defaults = recipes.defaults
    named = recipes.definitions.get(name, Recipe())
    planning = named.planning or defaults.planning or builtin.planning
    if plan_requested and name == "pr-only":
        raise ConfigError("Select a planning recipe. The pr-only shortcut skips planning.")
    needs_plan = plan_requested or (
        name != "pr-only" and planning == "if_missing" and not (has_plan or use_brief)
    )
    if "plan_review" in config.project.required_reviews and not (needs_plan or has_plan):
        raise ConfigError(
            f"{name} cannot skip plan_review. Use a reviewed plan or choose a planning recipe."
        )

    def participant(tool: AIToolID | None) -> Participant:
        selected = tool or config.ai.default_tool
        if not selected:
            raise ConfigError("Choose ai.default_tool in .wade.yml before starting this recipe.")
        choice = config.models.get(selected, {}).get(complexity or Complexity.MEDIUM, ModelChoice())
        return Participant(tool=selected, model=choice.model, effort=choice.effort)

    def specialist(name: Literal["test_writer", "docs_writer"]) -> Participant | None:
        tool = getattr(named, name)
        if tool is None:
            tool = getattr(defaults, name)
        return participant(tool) if tool else None

    pair = named.alternatives if named.alternatives is not None else defaults.alternatives
    test_writer = specialist("test_writer")
    if test_writer and not config.checks.code:
        raise ConfigError("A test_writer needs a trusted test command in checks.code.")
    writer = participant(named.writer or defaults.writer)
    planner = participant(named.planner or defaults.planner or writer.tool) if needs_plan else None
    implementation = _review(config, name, "implementation_review") if name != "pr-only" else None
    required = config.project.required_reviews
    published_review = _review(config, name, "pr_review")
    problem = ""
    if "pr_review" in required:
        problem = _pr_problem(config, name, published_review)

    def stage_choice(stage: Stage, settings: Review | None) -> ReviewChoice | None:
        published = stage == "pr_review"
        mandatory = stage in required
        if settings is None:
            if mandatory and not published:
                raise ConfigError(
                    f"{name} cannot skip {stage}. Choose a recipe that includes this stage."
                )
            return None
        runner = settings.runner or _RUNNERS[stage][0]
        author = planner if stage == "plan_review" else writer
        reviewer = (
            participant(settings.tool or (author.tool if author else None))
            if runner == "wade"
            else None
        )
        return ReviewChoice(
            runner=runner,
            reviewer=reviewer,
            profile=settings.profile or {"comitia": "prd-review", "magoo": "standard"}.get(runner),
            bots=tuple(dict.fromkeys(settings.bots or ())),
            automatic=tuple(
                name
                for name in dict.fromkeys(settings.bots or ())
                if name in config.project.automatic_bots
            ),
            reviewers=tuple(dict.fromkeys(name.lower() for name in settings.reviewers or ())),
            max_rounds=settings.max_rounds or 1,
            required=not published or mandatory,
            optional=published and name == "quick-fix" and not mandatory,
        )

    docs_check = (
        named.docs_check if named.docs_check is not None else defaults.docs_check is not False
    )
    recipe = ResolvedRecipe(
        docs_check=docs_check,
        helper_timeout_seconds=named.helper_timeout_seconds
        or defaults.helper_timeout_seconds
        or 900,
        name=name,
        reason=reason,
        complexity=complexity,
        planning="new"
        if needs_plan
        else "reuse"
        if has_plan
        else "brief"
        if use_brief
        else "direct",
        planner=planner,
        writer=writer,
        alternatives=(participant(pair[0]), participant(pair[1])) if pair else None,
        test_writer=test_writer,
        docs_writer=specialist("docs_writer") if docs_check else None,
        plan_review=stage_choice("plan_review", _review(config, name, "plan_review"))
        if needs_plan
        else None,
        implementation_review=stage_choice("implementation_review", implementation),
        pr_review=stage_choice("pr_review", published_review),
        max_repairs=named.max_repairs or defaults.max_repairs or 2,
    )
    return recipe, problem

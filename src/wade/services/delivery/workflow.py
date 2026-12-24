"""Draw a resolved recipe. The engine decides what runs. This only names its stages."""

from __future__ import annotations

from typing import get_args

from wade.models.recipe import DeliveryConfig, ResolvedRecipe, ReviewChoice
from wade.models.workflow import Route, StageKey, WorkflowStage
from wade.services.delivery import summary

_LABELS: dict[StageKey, str] = {
    "prepare": "Prepare",
    "plan": "Plan",
    "plan_review": "Plan review",
    "test_first": "Test first",
    "compare": "Compare",
    "write": "Write",
    "checks": "Checks",
    "implementation_review": "Implementation review",
    "docs": "Docs check",
    "publish": "Pull request",
    "pr_review": "PR review",
    "merge": "Merge",
}
_ORDER: tuple[StageKey, ...] = get_args(StageKey)
_FIXED: tuple[StageKey, ...] = ("prepare", "write", "checks", "docs", "publish", "merge")


def outline(required: tuple[str, ...] = ()) -> tuple[WorkflowStage, ...]:
    """The stages without their details, for a recipe that cannot run yet."""
    return tuple(
        WorkflowStage(
            key=key,
            label=_LABELS[key],
            state="unknown",
            fixed=key in _FIXED,
            required=key in required,
        )
        for key in _ORDER
    )


def _runs(detail: str, *lines: str, routes: tuple[Route, ...] = ()) -> dict[str, object]:
    return {"state": "runs", "detail": detail, "lines": lines, "routes": routes}


def _skipped(reason: str) -> dict[str, object]:
    return {"state": "skipped", "detail": reason}


def _used(number: int, noun: str) -> Route:
    plural = "" if number == 1 else "s"
    return Route(when=f"{number} {noun}{plural} used", then="WADE asks before another one")


def _review(choice: ReviewChoice, then: str) -> dict[str, object]:
    return _runs(
        summary.review(choice),
        routes=(Route(when="Blocking findings", then=then), _used(choice.max_rounds, "round")),
    )


def _planning(config: DeliveryConfig, recipe: ResolvedRecipe) -> dict[StageKey, dict[str, object]]:
    if not recipe.planner:
        reasons = {"reuse": "Reuses the accepted plan", "brief": "Uses the task as written"}
        return {
            "plan": _skipped(reasons.get(recipe.planning, "Goes straight to writing")),
            "plan_review": _skipped("No new plan to review"),
        }
    review = recipe.plan_review
    return {
        "plan": _runs(
            summary.person(recipe.planner), f"Plan cleanup with {config.methods.plan_cleanup}"
        ),
        "plan_review": _review(review, "Back to the plan before any code")
        if review
        else _skipped("Skipped by this recipe"),
    }


def _writing(config: DeliveryConfig, recipe: ResolvedRecipe) -> dict[StageKey, dict[str, object]]:
    test, compare = _skipped("Off"), _skipped("Off")
    if recipe.test_writer:
        test = _runs(
            summary.person(recipe.test_writer),
            "Writes a test and shows it failing before the fix",
            routes=(Route(when="It passes, or fails for another reason", then="WADE stops here"),),
        )
    if recipe.alternatives:
        first, second = recipe.alternatives
        compare = _runs(
            "Two proposals from the same commit",
            f"A · {summary.person(first)}",
            f"B · {summary.person(second)}",
            routes=(Route(when="Both are ready", then="You choose one, or the writer continues"),),
        )
    checks = [*config.checks.code, *config.checks.docs]
    if config.knowledge.enabled:
        checks.append("Knowledge history")
    return {
        "test_first": test,
        "compare": compare,
        "write": _runs(
            summary.person(recipe.writer),
            f"Code cleanup with {config.methods.implementation_cleanup}",
        ),
        "checks": _runs(
            "After a sync with the base branch",
            *(dict.fromkeys(checks) or ("No checks configured",)),
            routes=(
                Route(when="A check fails", then="The writer repairs it, then checks run again"),
                _used(recipe.max_repairs, "repair"),
            ),
        ),
    }


def _docs(recipe: ResolvedRecipe) -> dict[str, object]:
    review = recipe.implementation_review
    where = f"Separately · {summary.person(recipe.writer)}"
    if review and review.reviewer:
        where = "Part of the implementation review"
    if not recipe.docs_writer:
        missing = Route(when="Documentation missing", then="The writer adds it, then checks again")
        return _runs(where, routes=(missing,))
    helper = summary.person(recipe.docs_writer)
    return _runs(
        where,
        routes=(
            Route(when="Only documentation missing", then=f"{helper} adds it, then checks again"),
            Route(when="Code needs a repair too", then="The writer does both"),
        ),
    )


def draw(config: DeliveryConfig, recipe: ResolvedRecipe) -> tuple[WorkflowStage, ...]:
    """Every stage in the order WADE runs it, including the ones this recipe leaves out."""
    code, published = recipe.implementation_review, recipe.pr_review
    found: dict[StageKey, dict[str, object]] = {
        "prepare": _runs("A separate checkout of the base branch", *config.project.setup),
        **_planning(config, recipe),
        **_writing(config, recipe),
        "implementation_review": _review(code, "The writer repairs them, then checks again")
        if code
        else _skipped("Skipped by this recipe"),
        "docs": _docs(recipe),
        "publish": _runs(
            "Opens ready for review",
            routes=(
                Route(when="The base branch moved", then="Sync, check and review again"),
                Route(when="Only part of the task is done", then="WADE asks before sharing it"),
            ),
        ),
        "pr_review": _skipped("WADE requests no review"),
        "merge": _runs("You confirm it once checks and required reviews pass"),
    }
    if published:
        fix = Route(when="Changes requested", then="Fix them in the same pull request")
        found["pr_review"] = _runs(summary.review(published), routes=(fix,))
        if published.optional:
            found["pr_review"]["state"] = "optional"
    return tuple(
        stage.model_copy(update=found[stage.key])
        for stage in outline(config.project.required_reviews)
    )

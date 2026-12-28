"""Draw a resolved recipe. The engine decides what runs. This only names its stages."""

from __future__ import annotations

from typing import get_args

from wade.models.recipe import DeliveryConfig, Participant, ResolvedRecipe, ReviewChoice
from wade.models.stage import Route, StageKey, WorkflowStage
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


def _skipped(reason: str) -> dict[str, object]:
    return {"state": "skipped", "detail": reason, "note": reason}


def _runs(
    detail: str,
    *lines: str,
    by: Participant | None = None,
    routes: tuple[Route, ...] = (),
    **node: object,
) -> dict[str, object]:
    if by:
        model = " · ".join(value for value in (by.model, by.effort) if value)
        node = {"tools": (by.tool,), "note": model or "Tool default", **node}
    return {"state": "runs", "detail": detail, "lines": lines, "routes": routes, **node}


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _used(number: int, noun: str) -> Route:
    return Route(when=f"{_count(number, noun)} used", then="WADE asks before another one")


def _review(choice: ReviewChoice, *back: Route) -> dict[str, object]:
    return _runs(
        summary.review(choice),
        by=choice.reviewer,
        routes=(*back, _used(choice.max_rounds, "round")),
        limit=_count(choice.max_rounds, "round"),
        **({} if choice.reviewer else {"tools": (choice.runner,), "note": choice.profile or ""}),
    )


def _planning(config: DeliveryConfig, recipe: ResolvedRecipe) -> dict[StageKey, dict[str, object]]:
    if not recipe.planner:
        reasons = {"reuse": "Reuses the accepted plan", "brief": "Uses the task as written"}
        return {
            "plan": _skipped(reasons.get(recipe.planning, "Goes straight to writing")),
            "plan_review": _skipped("No new plan to review"),
        }
    review = recipe.plan_review
    back = Route(when="Blocking findings", then="Back to the plan before any code", to="plan")
    return {
        "plan": _runs(
            summary.person(recipe.planner),
            f"Plan cleanup with {config.methods.plan_cleanup}",
            by=recipe.planner,
        ),
        "plan_review": _review(review, back) if review else _skipped("Skipped by this recipe"),
    }


def _writing(config: DeliveryConfig, recipe: ResolvedRecipe) -> dict[StageKey, dict[str, object]]:
    test, compare = _skipped("Off"), _skipped("Off")
    if recipe.test_writer:
        test = _runs(
            summary.person(recipe.test_writer),
            "Writes a test and shows it failing before the fix",
            by=recipe.test_writer,
            routes=(Route(when="It passes, or fails for another reason", then="WADE stops here"),),
        )
    if recipe.alternatives:
        first, second = recipe.alternatives
        compare = _runs(
            "Two proposals from the same commit",
            f"A · {summary.person(first)}",
            f"B · {summary.person(second)}",
            routes=(
                Route(when="You choose a proposal", then="It goes to the checks", to="checks"),
                Route(when="You choose neither", then="The writer starts", to="write"),
            ),
            tools=(first.tool, second.tool),
            note="You choose one",
        )
    checks = [*config.checks.code, *config.checks.docs]
    if config.knowledge.enabled:
        checks.append("Knowledge history")
    checks = list(dict.fromkeys(checks))
    write = _runs(
        summary.person(recipe.writer),
        f"Code cleanup with {config.methods.implementation_cleanup}",
        by=recipe.writer,
        limit=_count(recipe.max_repairs, "repair"),
    )
    if recipe.alternatives:
        needed = "Only if you choose neither proposal, or something needs a repair"
        write.update(state="optional", fixed=False, lines=(needed,))
    return {
        "test_first": test,
        "compare": compare,
        "write": write,
        "checks": _runs(
            "After a sync with the base branch",
            *(checks or ["No checks configured"]),
            routes=(
                Route(
                    when="A check fails",
                    then="The writer repairs it, then checks run again",
                    to="write",
                ),
                _used(recipe.max_repairs, "repair"),
            ),
            note=_count(len(checks), "check") if checks else "No checks configured",
        ),
    }


def _docs(recipe: ResolvedRecipe) -> tuple[dict[str, object], tuple[Route, ...]]:
    """The docs check and its ways back. WADE picks a repair once every finding is in."""
    review, helper = recipe.implementation_review, recipe.docs_writer
    routes: tuple[Route, ...]
    if helper:
        name = summary.person(helper)
        routes = (
            Route(
                when="Only documentation missing",
                then=f"{name} adds it, then checks again",
                to="checks",
            ),
            Route(when="Code needs a repair too", then="The writer does both", to="write"),
        )
    else:
        routes = (
            Route(
                when="Documentation missing",
                then="The writer adds it, then checks again",
                to="write",
            ),
        )
    limit = "docs writer" if helper else ""
    if review and review.reviewer:
        where = "Part of the implementation review"
        return _runs(where, routes=routes, note="In the same review", limit=limit), ()
    where = f"Separately · {summary.person(recipe.writer)}"
    if review:
        # Magoo reads only code, so this call runs first and its result waits for the findings.
        return _runs(where, "Repairs wait for the review", by=recipe.writer, limit=limit), routes[
            :1
        ]
    return _runs(where, by=recipe.writer, routes=routes, limit=limit), ()


def _published(choice: ReviewChoice | None) -> dict[str, object]:
    if not choice:
        return _skipped("WADE requests no review")
    names = ", ".join((*choice.reviewers, *choice.bots))
    if choice.required and choice.runner == "github" and not names:
        return _runs(
            "Choose a reviewer or bot, or select Magoo before starting.",
            tools=("github",),
            note="Reviewer needed",
        )
    who = names or ("Open for human review" if choice.runner == "github" else choice.profile or "")
    fix = Route(when="Changes requested", then="Fix them in the same pull request", to="write")
    stage = _runs(
        summary.review(choice),
        routes=(fix,),
        tools=(choice.runner,),
        note=who,
        limit=_count(choice.max_rounds, "round") if names or choice.runner == "magoo" else "",
    )
    return {**stage, "state": "optional"} if _without_review(choice) else stage


def _without_review(choice: ReviewChoice | None) -> Route | None:
    """The way past a PR review that nobody has to do."""
    if choice and choice.optional:
        return Route(when="You skip the review", then="You can merge without it", to="merge")
    if choice and not (
        choice.required or choice.runner == "magoo" or choice.bots or choice.reviewers
    ):
        return Route(when="Nobody reviews it", then="You can merge if GitHub allows it", to="merge")
    return None


def draw(config: DeliveryConfig, recipe: ResolvedRecipe) -> tuple[WorkflowStage, ...]:
    """Every stage in the order WADE runs it, including the ones this recipe leaves out."""
    code = recipe.implementation_review
    repair = Route(
        when="Blocking findings", then="The writer repairs them, then checks again", to="write"
    )
    again = (
        "Sync, check and review again" if code else "Sync, then repeat the checks and docs check"
    )
    moved = Route(when="The base branch moved", then=again, to="checks")
    docs, later = _docs(recipe)
    without = _without_review(recipe.pr_review)
    partial = Route(when="Only part of the task is done", then="WADE asks before sharing it")
    found: dict[StageKey, dict[str, object]] = {
        "prepare": _runs(
            "A separate checkout of the base branch",
            *config.project.setup,
            note="A separate checkout",
        ),
        **_planning(config, recipe),
        **_writing(config, recipe),
        "implementation_review": _review(code, repair, *later)
        if code
        else _skipped("Skipped by this recipe"),
        "docs": docs,
        "publish": _runs(
            "Opens ready for review",
            routes=(moved, partial, *([without] if without else [])),
            note="Opens ready for review",
        ),
        "pr_review": _published(recipe.pr_review),
        "merge": _runs(
            "You confirm it once checks and required reviews pass", note="When you confirm"
        ),
    }
    stages = {
        stage.key: stage.model_copy(update=found[stage.key])
        for stage in outline(config.project.required_reviews)
    }
    if code and code.runner == "magoo":
        order = list(stages)
        at = order.index("implementation_review")
        order[at : at + 2] = "docs", "implementation_review"
        return tuple(stages[key] for key in order)
    return tuple(stages.values())

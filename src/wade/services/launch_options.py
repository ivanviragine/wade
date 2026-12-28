"""Recipes and optional actions for one launch. The CLI and the browser offer the same ones."""

from __future__ import annotations

from wade.models.job import Fact
from wade.models.launch import LaunchChoice, LaunchOffer
from wade.models.recipe import DeliveryTarget, Preview, ResolvedRecipe
from wade.models.run import StatusAction
from wade.services import task_status
from wade.services.delivery import coordination
from wade.services.delivery.records import DeliveryError
from wade.ui.console import literal


def offered(target: DeliveryTarget, recipe: ResolvedRecipe) -> LaunchOffer:
    moves, warnings = task_status.options(target)
    return LaunchOffer(
        moves=moves,
        automatic=task_status.automatic(target),
        warnings=warnings,
        reviewers=coordination.recipients(recipe.pr_review),
        may_skip_plan=recipe.planning in ("new", "brief")
        and "plan_review" not in target.config.project.required_reviews,
    )


def accept(offer: LaunchOffer, choice: LaunchChoice) -> tuple[StatusAction, ...]:
    """The moves to include. A choice this project no longer offers stops before any question."""
    moves = offer.automatic if choice.moves is None else choice.moves
    if any(move not in offer.moves for move in moves):
        raise DeliveryError("The project's status updates changed. Choose them again.")
    if choice.reviewers and choice.reviewers != offer.reviewers:
        raise DeliveryError("The recipe's reviewers changed. Choose them again.")
    return moves


def included(
    preview: Preview, moves: tuple[StatusAction, ...], reviewers: str = ""
) -> tuple[Fact, ...]:
    lines = [f"Request {reviewers} when ready"] if reviewers else []
    lines += [task_status.describe(preview, move) for move in moves]
    return tuple(Fact(label="Included", value=literal(line)) for line in lines)

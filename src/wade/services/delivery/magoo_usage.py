"""Read optional detail without using it to reconstruct or change the frozen subtotal."""

from __future__ import annotations

from contextlib import suppress
from decimal import Decimal, DecimalException
from typing import get_args

from wade.models.magoo import History
from wade.models.magoo_usage import Activity, Estimate, Impact, Phase, ReviewDetails, Segment
from wade.models.review_panel import Sessions, Summary

_UNITS = {
    "reported_cost_usd": "USD",
    "duration_seconds": "seconds",
    "input_tokens": "tokens",
    "output_tokens": "tokens",
    "cached_tokens": "tokens",
    "cache_creation_tokens": "tokens",
    "reasoning_tokens": "tokens",
    "total_tokens": "tokens",
    "premium_requests": "requests",
    "tool_steps": "steps",
}


def _activity(value: object, review: Summary, name: str) -> Activity | None:
    follow = name == "follow_up"
    try:
        part = Segment.model_validate(value)
        if (
            part.owner != "magoo"
            or part.run != review.run
            or part.segment != name
            or part.frozen == follow
            or (part.revision < review.revision if follow else part.revision != review.revision)
            or sum(part.outcomes.values()) != part.returned
        ):
            return None
        return Activity(
            revision=part.revision,
            returned=part.returned,
            uncertain=part.uncertain,
            refused=part.refused,
            unsuccessful=part.returned - part.outcomes.get("succeeded", 0),
            metrics={
                k: v
                for k, v in part.metrics.items()
                if _UNITS.get(k) == v.unit and (v.reported or k == "reported_cost_usd")
            },
        )
    except ValueError:
        return None


def _within_review(result: ReviewDetails, review: Summary) -> bool:
    # Some phases may be absent or unsupported. The ones we show must fit
    # inside the sealed review, even when only some calls reported a price.
    phases = result.phases.values()
    charges = [phase.metrics["reported_cost_usd"] for phase in phases]
    cost = review.metrics["reported_cost_usd"]
    try:
        return (
            sum(p.returned for p in phases) <= review.returned
            and sum(p.refused for p in phases) <= review.refused
            and (
                review.uncertain is None
                or sum(p.uncertain or 0 for p in phases) <= review.uncertain
            )
            and sum(c.reported for c in charges) <= cost.reported
            and sum((c.amount or Decimal(0) for c in charges), Decimal(0)) <= (cost.amount or 0)
        )
    except DecimalException:
        return False


def details(row: History, sessions: Sessions) -> ReviewDetails:
    review = sessions.summary
    assert review and review.owner == "magoo" and review.run == row.run
    result = ReviewDetails(run=review.run, revision=review.revision)
    if isinstance(row.phases, dict):
        for phase in get_args(Phase):
            if item := _activity(row.phases.get(phase), review, phase):
                result.phases[phase] = item
        if not _within_review(result, review):
            result.phases.clear()
    with suppress(ValueError):
        preview = Estimate.model_validate(row.preview)
        if preview.samples:
            if not sessions.fully_priced:
                preview.usd = None
                preview.cost_samples = 0
            result.preview = preview
    with suppress(ValueError, TypeError):
        impact = Impact.from_report(row.impact)
        if impact.prior == row.prior:
            result.impact = impact
    result.follow_up = _activity(row.follow_up, review, "follow_up")
    return result

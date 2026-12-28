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
                if _UNITS.get(k) == v.unit
                and (follow or (k in review.metrics and review.metrics[k].unit == v.unit))
                and (v.reported or k in {"reported_cost_usd", "duration_seconds"})
            },
        )
    except ValueError:
        return None


def _within_review(result: ReviewDetails, review: Summary) -> bool:
    # Some phases may be absent or unsupported. The ones we show must fit
    # inside the sealed review, even when only some calls reported a price.
    phases = result.phases.values()
    try:
        for name, total in review.metrics.items():
            measured = [p for p in phases if name in p.metrics]
            if not measured:
                continue
            count = sum(p.metrics[name].reported for p in measured)
            # Only calls outside these phases could supply a missing reading.
            unseen = review.returned - sum(p.returned for p in measured)
            if not count <= total.reported <= count + unseen:
                return False
            amount = sum((p.metrics[name].amount or Decimal(0) for p in measured), Decimal(0))
            if amount > (total.amount or 0):
                return False
            # With complete coverage, there are no more readings to explain a difference.
            if count == total.reported and amount != (total.amount or 0):
                return False
        return (
            sum(p.returned for p in phases) <= review.returned
            and sum(p.refused for p in phases) <= review.refused
            and (
                review.uncertain is None
                or sum(p.uncertain or 0 for p in phases) <= review.uncertain
            )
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

"""Compare like work. Every row counts distinct runs and distinct attempts."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from math import fsum
from statistics import median
from typing import Literal

from wade.models.outcomes import Comparison, Counts, Execution, Sample, Statistics
from wade.models.recipe import Stage
from wade.models.task import Complexity

_COMPLETE = {
    "approved",
    "clean",
    "changes requested",
    "findings",
    "documentation required",
    "incomplete coverage",
}
_Key = tuple[str, Complexity | None, bool, Literal["recipe", "pair", "reviewer"], str, Stage | None]


def price(item: Execution) -> float | None:
    if item.sessions:
        return item.sessions.reported_cost_usd
    for candidate in (item.usage, item.fallback):
        if (
            candidate
            and candidate.scope == "invocation"
            and candidate.source.strip()
            and candidate.reported_cost_usd is not None
        ):
            return candidate.reported_cost_usd
    return None


def distinct(items: list[Execution]) -> list[Execution]:
    chosen: dict[str, Execution] = {}
    for item in sorted(items, key=lambda a: (a.started, a.id)):
        key = item.panel_key or item.id
        old = chosen.get(key)
        if not old or (
            item.sessions
            and (
                not old.sessions
                or (
                    item.sessions.summary
                    and (
                        not old.sessions.summary
                        or old.sessions.summary.revision < item.sessions.summary.revision
                    )
                )
            )
        ):
            chosen[key] = item
    return list(chosen.values())


def _counts(samples: list[Sample], attempts: dict[str, Execution]) -> Counts:
    ids = {key for sample in samples for key in sample.attempts}
    elapsed = [s.elapsed_seconds for s in samples if s.elapsed_seconds is not None]
    observed = [s.downstream for s in samples if s.downstream]
    costs = []
    partial_panels = 0
    work = distinct([attempts[key] for key in ids])
    for item in work:
        cost = price(item)
        if cost is not None:
            costs.append(cost)
            if item.sessions and not item.sessions.fully_priced:
                partial_panels += 1
    return Counts(
        samples=len(samples),
        delivered=sum(s.delivered is not None for s in samples),
        merged_unchanged=sum(
            d.state == "merged" and not (d.changed_base or d.changed_head) for d in observed
        ),
        changed=sum(d.changed_base or d.changed_head for d in observed),
        missing_outcome=sum(s.delivered is not None and not s.downstream for s in samples),
        attempts=len(work),
        failed_attempts=sum(item.outcome not in {"running", "succeeded"} for item in work),
        reported_usd=fsum(costs) if costs else None,
        missing_cost=len(work) - len(costs),
        partial_panels=partial_panels,
        median_elapsed_seconds=median(elapsed) if elapsed else None,
        missing_elapsed=len(samples) - len(elapsed),
        interventions=sum(s.interventions for s in samples),
        repairs=sum(s.repairs for s in samples),
        reworked=sum(any(r.revised for r in s.reviews) for s in samples),
    )


def compare(samples: list[Sample], attempts: dict[str, Execution], gaps: list[str]) -> Statistics:
    groups: dict[_Key, list[Sample]] = defaultdict(list)
    complete: dict[_Key, int] = defaultdict(int)
    for sample in samples:
        cohort = sample.kind, sample.complexity, sample.had_plan
        groups[*cohort, "recipe", f"{sample.recipe}@{sample.revision}", None].append(sample)
        for review in sample.reviews:
            role = "planner" if review.stage == "plan_review" else "writer"
            authors = {
                attempts[k].actor
                for k in sample.attempts
                if attempts[k].stage == role
                or (role == "writer" and k == sample.selected_alternative)
            }
            for reviewer, result in review.reviewers.items():
                key: _Key = (*cohort, "reviewer", reviewer, review.stage)
                groups[key].append(sample)
                complete[key] += result in _COMPLETE
                if len(authors) == 1:
                    pair = f"{next(iter(authors))} → {reviewer}"
                    key = (*cohort, "pair", pair, review.stage)
                    groups[key].append(sample)
                    complete[key] += result in _COMPLETE

    rows = []
    for key, members in groups.items():
        kind, complexity, had_plan, dimension, name, stage = key
        rows.append(
            Comparison(
                kind=kind,
                complexity=complexity,
                had_plan=had_plan,
                dimension=dimension,
                name=name,
                stage=stage,
                completed_reviews=complete[key],
                **_counts(members, attempts).model_dump(),
            )
        )
    return Statistics(
        as_of=datetime.now(UTC),
        gaps=tuple(dict.fromkeys(gaps)),
        totals=_counts(samples, attempts),
        comparisons=tuple(rows),
        samples=tuple(samples),
        attempts=tuple(attempts.values()),
    )

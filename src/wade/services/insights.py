"""Answer cost questions using only visible receipts. No agent or provider probes."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path
from statistics import median

from wade.models.insights import (
    Breakdown,
    Driver,
    Estimate,
    Forecast,
    Insights,
    OwnerUsage,
    ReviewRound,
    Snapshot,
    SourcedCosts,
    WorkCost,
)
from wade.models.outcomes import Sample, Statistics
from wade.models.receipts import Line, Receipt, Receipts
from wade.utils.safe_state import read_state_file

_RULES = (
    ("documentation", r"docs?|document(?:ation)?|readme|changelog"),
    ("testing", r"tests?|testing|coverage|fixtures?"),
    ("bugfix", r"fix(?:es)?|bug(?:fix)?|regression|crash|broken|repair"),
    ("refactor", r"refactor(?:ing)?|simplify|cleanup|extract|rename"),
    ("maintenance", r"bump|upgrade|release|chore|deps|dependencies|ci"),
    ("performance", r"perf|optimize|speed|performance|latency"),
    ("feature", r"feat(?:ure)?|add|support|implement|enable|introduce"),
)
_Key = tuple[str, str, str, str, tuple[str, ...], str]


def category(title: str | None) -> str:
    """Use the first explicit work cue. Unknown titles stay out of forecasts."""
    words = re.split(r"[^a-z]+", (title or "").lower())
    for word in words:
        for name, pattern in _RULES:
            if word and re.fullmatch(pattern, word):
                return name
    return "other"


def _read(gaps: list[str]) -> Snapshot | None:
    path = Path.home()
    name = "usage-estimates.json"
    if not (path / ".wade" / name).is_file():
        return None
    raw = read_state_file(path, (), name, max_bytes=16 * 1024 * 1024)
    try:
        snapshot = Snapshot.model_validate_json(raw or b"")
        if len({r.attempt_id for r in snapshot.estimates}) != len(snapshot.estimates):
            raise ValueError("Duplicate estimate")
    except ValueError:
        gaps.append("Ignored invalid or unreadable Crossby estimate snapshot.")
        return None
    if snapshot.estimation_skipped_records:
        gaps.append("Crossby skipped records when estimating. Coverage may be partial.")
    return snapshot


def _link(line: Line, prices: dict[str, Estimate]) -> Estimate | None:
    if not line.link or line.reported_usd is not None or line.panel:
        return None
    key, tool, model = line.link
    estimate = prices.get(key)
    if (
        estimate
        and estimate.app == "wade"
        and estimate.workflow == "wade." + line.stage
        and estimate.tool == tool
        and estimate.model == model
        and estimate.started_at == line.started
        and (estimate.method != "peer_median" or estimate.samples >= 5)
    ):
        return estimate
    return None


def _sum(values: Iterable[Decimal | None]) -> Decimal | None:
    known = [v for v in values if v is not None]
    return sum(known, Decimal(0)) if known else None


def _sources(reported: Decimal | None, estimates: list[Estimate]) -> dict[str, Decimal]:
    values = {"provider": reported} if reported is not None else {}
    for estimate in estimates:
        # Original v1 snapshots only distinguish plan allocations and peer medians.
        if estimate.method == "peer_median":
            source = "history"
        elif estimate.price_source in ("manual", "public"):
            source = estimate.price_source
        else:
            source = "unknown"
        key = "calculated_" + source
        values[key] = values.get(key, Decimal(0)) + estimate.estimated_usd
    return values


def _rollup(rows: Iterable[SourcedCosts]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        for source, amount in row.cost_sources.items():
            totals[source] += amount
    return dict(totals)


def _describe(
    r: Receipt, samples: list[Sample], name: str, prices: dict[str, Estimate]
) -> WorkCost:
    titles = [s.title for s in samples if s.title]
    categories = {category(t) for t in titles}
    complexity = {s.complexity for s in samples}
    subsets: dict[tuple[str, str, str | None, tuple[str, ...], str | None], list[Line]] = (
        defaultdict(list)
    )
    rounds = []
    for line in sorted(r.lines, key=lambda a: a.started):
        subsets[line.stage, line.actor, line.provider, line.observed_models, line.basis].append(
            line
        )
        if line.panel:
            impact = line.magoo.impact if line.magoo else None
            rounds.append(
                ReviewRound(
                    stage=line.stage,
                    actor=line.actor,
                    reported_usd=line.reported_usd,
                    partial=bool(line.reason),
                    outcomes=line.signals,
                    claims=impact.claims if impact else None,
                    confirmed=impact.confirmed_claims if impact else None,
                    dropped=impact.dropped_claims if impact else None,
                )
            )
    drivers = []
    methods: Counter[str] = Counter()
    for (stage, actor, provider, models, basis), lines in subsets.items():
        inferred = [e for line in lines if (e := _link(line, prices))]
        methods.update(e.method for e in inferred)
        reported = _sum(line.reported_usd for line in lines)
        drivers.append(
            Driver(
                stage=stage,
                actor=actor,
                provider=provider,
                models=models,
                basis=basis,
                attempts=len(lines),
                priced=sum(line.reported_usd is not None and not line.reason for line in lines),
                reported_usd=reported,
                cost_sources=_sources(reported, inferred),
                estimated_usd=_sum(e.estimated_usd for e in inferred),
            )
        )
    drivers.sort(
        key=lambda d: d.reported_usd if d.reported_usd is not None else Decimal(-1), reverse=True
    )
    return WorkCost(
        cost_sources=_rollup(drivers),
        name=name,
        identifier=r.task.task_id if r.task else str(r.pr.number) if r.pr else None,
        title=titles[0] if titles and r.bucket == "assigned" else None,
        category=next(iter(categories))
        if len(categories) == 1
        else "mixed"
        if categories
        else "other",
        complexity=next(iter(complexity)) if len(complexity) == 1 else None,
        recipes=tuple(sorted({s.recipe for s in samples})),
        runs=r.runs,
        delivered=r.delivered,
        merged=r.merged,
        unknown_outcomes=r.unknown_outcomes,
        reworked=r.reworked,
        reported_usd=r.reported_usd,
        estimated_usd=_sum(d.estimated_usd for d in drivers),
        methods=dict(methods),
        unknown_direct=r.direct - r.direct_priced - methods.total(),
        incomplete_panels=r.incomplete_panels,
        review_usd=_sum(line.reported_usd for line in r.lines if line.stage.endswith("_review")),
        implementation_usd=_sum(
            line.reported_usd
            for line in r.lines
            if line.stage in {"writer", "alternative", "test_writer", "docs_writer"}
        ),
        retries=sum(line.retry for line in r.lines),
        retry_usd=r.retry_usd,
        unsuccessful=sum(line.outcome not in ("succeeded", "running") for line in r.lines),
        unsuccessful_usd=r.unsuccessful_usd,
        unselected_usd=r.unselected_usd,
        drivers=tuple(drivers),
        panels=tuple(rounds),
    )


def _eligible(r: Receipt, work: WorkCost, samples: list[Sample]) -> str | None:
    if r.bucket != "assigned" or len(samples) != 1 or len(samples[0].attempts) != len(r.lines):
        return "shared_or_multiple_runs"
    s = samples[0]
    if s.kind != "implementation" or not s.delivered or s.draft is not False:
        return "draft_or_not_delivered_implementation"
    if not work.complexity or work.category in {"mixed", "other"} or s.elapsed_seconds is None:
        return "missing_context"
    if (
        not r.lines
        or r.reported_usd is None
        or any(
            line.reason or line.reported_usd is None or line.outcome in {"running", "interrupted"}
            for line in r.lines
        )
    ):
        return "incomplete_or_conflicting"
    if (
        any(not line.basis or line.basis in {"unknown", "mixed"} for line in r.lines)
        or len({line.basis for line in r.lines}) != 1
    ):
        return "unknown_or_mixed_basis"
    if any(
        line.actor == "unknown" or ("/default" in line.actor and not line.observed_models)
        for line in r.lines
    ):
        return "unknown_model"
    return None


def _forecasts(
    grouped: dict[_Key, list[tuple[Sample, WorkCost]]], excluded: Counter[str]
) -> tuple[Forecast, ...]:
    results = []
    for (kind, level, recipe, revision, actors, basis), items in grouped.items():
        if len(items) < 3:
            excluded["fewer_than_three_peers"] += len(items)
            continue
        costs = sorted(w.reported_usd for _, w in items if w.reported_usd is not None)
        elapsed = [s.elapsed_seconds for s, _ in items if s.elapsed_seconds is not None]
        results.append(
            Forecast(
                category=kind,
                complexity=level,
                recipe=recipe,
                revision=revision,
                actors=actors,
                basis=basis,
                samples=len(items),
                median_usd=median(costs),
                p90_usd=costs[(9 * len(costs) - 1) // 10],
                median_seconds=median(elapsed),
                reworked=sum(w.reworked for _, w in items),
                retries=sum(w.retries for _, w in items),
                unknown_outcomes=sum(w.unknown_outcomes for _, w in items),
                merged_unchanged=sum(
                    bool(
                        s.downstream
                        and s.downstream.state == "merged"
                        and not (s.downstream.changed_head or s.downstream.changed_base)
                    )
                    for s, _ in items
                ),
            )
        )
    for i, row in enumerate(results):
        cheaper = [
            v.median_usd
            for v in results
            if (row.category, row.complexity, row.basis) == (v.category, v.complexity, v.basis)
            and v.median_usd < row.median_usd
            and v.recipe != row.recipe
        ]
        if cheaper:
            results[i] = row.model_copy(update={"median_gap_usd": row.median_usd - min(cheaper)})
    return tuple(sorted(results, key=lambda x: (x.category, x.complexity, x.basis, x.median_usd)))


def _owners(data: Statistics, prices: dict[str, Estimate]) -> tuple[OwnerUsage, ...]:
    """Independent Crossby history can include the same calls as native panels."""
    from crossby.models.usage_history import UsageAttempt

    groups: dict[tuple[str, str], list[UsageAttempt]] = defaultdict(list)
    for a in data.owner_calls:
        groups[a.app, a.tool.value].append(a)
    rows = []
    for (app, tool), calls in sorted(groups.items()):
        amounts = []
        failed = []
        inferred = []
        for a in calls:
            usage = a.usage
            if usage and usage.scope == "invocation" and usage.reported_cost_usd is not None:
                cost = Decimal(str(usage.reported_cost_usd))
                amounts.append(cost)
                if a.outcome != "succeeded":
                    failed.append(cost)
            elif (
                (e := prices.get(a.attempt_id))
                and e.app == app
                and e.tool == tool
                and e.model == a.model
                and e.workflow == a.workflow
                and e.started_at == a.started_at
                and (e.method != "peer_median" or e.samples >= 5)
            ):
                inferred.append(e)
        rows.append(
            OwnerUsage(
                app=app,
                tool=tool,
                calls=len(calls),
                priced=len(amounts),
                reported_usd=_sum(amounts),
                cost_sources=_sources(_sum(amounts), inferred),
                unsuccessful=sum(a.outcome != "succeeded" for a in calls),
                failed_usd=_sum(failed),
                estimated=len(inferred),
                estimated_usd=_sum(e.estimated_usd for e in inferred),
                methods=dict(Counter(e.method for e in inferred)),
                models=dict(
                    Counter(
                        a.model
                        if a.model and re.fullmatch(r"[\w.+:@-]{1,100}", a.model)
                        else "other"
                        for a in calls
                    ).most_common(8)
                ),
            )
        )
    return tuple(rows)


def _breakdown(rows: list[WorkCost]) -> Breakdown:
    """Aggregate before limiting chat rows. Every receipt belongs to one bucket."""
    bases: Counter[str] = Counter()
    for row in rows:
        for driver in row.drivers:
            if driver.reported_usd is not None:
                bases[driver.basis or "unknown"] += 1
    return Breakdown(
        cost_sources=_rollup(rows),
        groups=len(rows),
        assigned=sum(w.identifier is not None for w in rows),
        reported_usd=_sum(w.reported_usd for w in rows),
        estimated_usd=_sum(w.estimated_usd for w in rows),
        unknown_direct=sum(w.unknown_direct for w in rows),
        incomplete_panels=sum(w.incomplete_panels for w in rows),
        review_usd=_sum(w.review_usd for w in rows),
        implementation_usd=_sum(w.implementation_usd for w in rows),
        retries=sum(w.retries for w in rows),
        retry_usd=_sum(w.retry_usd for w in rows),
        unsuccessful=sum(w.unsuccessful for w in rows),
        unsuccessful_usd=_sum(w.unsuccessful_usd for w in rows),
        unselected_usd=_sum(w.unselected_usd for w in rows),
        reworked=sum(w.reworked for w in rows),
        deliveries=sum(w.delivered for w in rows),
        bases=dict(bases),
    )


def project(data: Statistics, receipts: Receipts) -> Insights:
    gaps = list(receipts.gaps)
    snapshot = _read(gaps)
    prices = {e.attempt_id: e for e in snapshot.estimates} if snapshot else {}
    scopes = {
        k: i for i, k in enumerate(sorted({r.task.scope for r in receipts.groups if r.task}), 1)
    }
    work = []
    samples: dict[object, list[Sample]] = defaultdict(list)
    for s in data.samples:
        samples[s.task if receipts.dimension == "task" else s.pr].append(s)
    grouped: dict[_Key, list[tuple[Sample, WorkCost]]] = defaultdict(list)
    excluded: Counter[str] = Counter()
    methods: Counter[str] = Counter()
    for r in receipts.groups:
        name = (
            f"{r.task.provider} · scope {scopes[r.task.scope]} · {r.task.task_id}"
            if r.task
            else f"PR #{r.pr.number}"
            if r.pr
            else r.bucket
        )
        members = samples[r.task or r.pr] if r.bucket != "shared" else []
        row = _describe(r, members, name, prices)
        work.append(row)
        methods.update(row.methods)
        if r.bucket != "assigned":
            continue
        if reason := _eligible(r, row, members):
            excluded[reason] += 1
            continue
        s = members[0]
        actors = tuple(
            sorted(
                {
                    f"{d.stage} · {d.actor}"
                    + (f" · {d.provider}" if d.provider else "")
                    + (" → " + ", ".join(sorted(d.models)) if d.models else "")
                    for d in row.drivers
                }
            )
        )
        grouped[
            row.category, str(row.complexity), s.recipe, s.revision, actors, str(r.lines[0].basis)
        ].append((s, row))
    work.sort(
        key=lambda w: w.reported_usd if w.reported_usd is not None else Decimal(-1), reverse=True
    )
    forecasts = _forecasts(grouped, excluded)
    categories: dict[str, list[WorkCost]] = defaultdict(list)
    for item in work:
        categories[item.category if item.identifier is not None else item.name].append(item)
    breakdown = _breakdown(work)
    return Insights(
        cost_sources=breakdown.cost_sources,
        breakdown=breakdown,
        by_category={name: _breakdown(rows) for name, rows in categories.items()},
        owner_usage=_owners(data, prices),
        dimension=receipts.dimension,
        as_of=data.as_of,
        snapshot_at=snapshot.generated_at if snapshot else None,
        reported_usd=receipts.reported_usd,
        estimated_usd=_sum(w.estimated_usd for w in work),
        methods=dict(methods),
        unknown_direct=sum(w.unknown_direct for w in work),
        incomplete_panels=sum(w.incomplete_panels for w in work),
        work=tuple(work),
        forecasts=forecasts,
        excluded=dict(excluded),
        gaps=tuple(gaps),
    )


def brief(report: Insights, target: str | None) -> dict[str, object]:
    """Bound model context and omit paths, attempts, tracker scopes and raw gap messages."""
    import json

    result = report.model_dump(mode="json", exclude={"gaps", "work", "forecasts"})
    result["gap_count"] = len(report.gaps)
    result["offline"] = True
    rows: list[dict[str, object]] = []
    selected = [w for w in report.work if target is None or w.identifier == target]
    for w in selected[:10]:
        row = w.model_dump(mode="json", exclude={"drivers", "panels"})
        row["drivers"] = [d.model_dump(mode="json") for d in w.drivers[:5]]
        row["panels"] = [p.model_dump(mode="json") for p in w.panels[-4:]]
        row["omitted_drivers"] = max(0, len(w.drivers) - 5)
        row["omitted_panels"] = max(0, len(w.panels) - 4)
        if len(json.dumps([*rows, row])) > 14000:
            break
        rows.append(row)
    result["work"] = rows
    result["work_omitted"] = len(report.work) - len(rows)
    forecasts: list[dict[str, object]] = []
    for f in report.forecasts[:10]:
        entry = f.model_dump(mode="json")
        if len(json.dumps([*forecasts, entry])) > 6000:
            break
        forecasts.append(entry)
    result["forecasts"] = forecasts
    result["forecasts_omitted"] = len(report.forecasts) - len(forecasts)
    return result

"""One cost fold for local task and pull request views."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, date
from decimal import Decimal
from statistics import median
from typing import Literal

from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.outcomes import Execution, Sample, Statistics
from wade.models.receipts import DeliveryCohort, Line, Receipt, Receipts
from wade.models.task import Complexity
from wade.services.statistics import distinct, price

_Key = TaskKey | PullRequestKey | Literal["shared", "unassigned"]


def _total(values: Iterable[Decimal | None]) -> Decimal | None:
    known = [v for v in values if v is not None]
    return sum(known, Decimal(0)) if known else None


def _line(a: Execution, selected: set[str], choices: set[str]) -> Line:
    panel = a.source == "panel"
    summary = a.sessions.summary if a.sessions else None
    cost = price(a)
    amount = Decimal(str(cost)) if cost is not None else None
    direct = (
        a.usage if a.usage and a.usage.scope == "invocation" and a.usage.source.strip() else None
    )
    source: str | None = a.source if direct else None
    conflict = None
    reason = None
    reading = direct
    if a.fallback and a.fallback.scope == "invocation":
        if (not direct or direct.reported_cost_usd is None) and amount is not None:
            reading = a.fallback
            source = "local"
        elif amount is not None and a.fallback.reported_cost_usd not in (None, cost):
            conflict = Decimal(str(a.fallback.reported_cost_usd))
            reason = "Local and shared prices differ. Using the shared reading."
    details = getattr(reading, "details", None)
    basis = getattr(details, "cost_basis", None)
    session = next((r for r in (a.usage, a.fallback) if r and r.scope == "session"), None)
    duration = a.provider_seconds
    tokens: dict[str, int] = {}
    session_tokens: dict[str, int] = {}
    for candidate, dest in ((direct, tokens), (session, session_tokens)):
        if not candidate:
            continue
        for name in (
            "input_tokens",
            "output_tokens",
            "cached_tokens",
            "total_tokens",
            "premium_requests",
            "tool_steps",
            "cache_creation_tokens",
            "reasoning_tokens",
        ):
            value = getattr(
                candidate, name, getattr(getattr(candidate, "details", None), name, None)
            )
            if value is not None:
                dest[name] = value
    if panel:
        source = "owner"
        if summary:
            amount = summary.metrics["reported_cost_usd"].amount
            basis = summary.basis
            time = summary.metrics.get("duration_seconds")
            duration = float(time.amount) if time and time.amount is not None else None
            for name, m in summary.metrics.items():
                if m.unit == "tokens" and m.amount is not None:
                    tokens[name] = int(m.amount)
        if not a.sessions or not a.sessions.fully_priced:
            reason = "Panel price coverage incomplete or unknown"
    elif amount is None:
        reason = (
            "Cumulative session only"
            if a.usage and a.usage.scope == "session"
            else "No verified invocation"
            if direct is None
            else "No price reported"
        )
    return Line(
        stage=a.stage,
        actor=a.actor,
        outcome=a.outcome,
        started=a.started,
        target=a.target,
        base=a.base,
        panel=panel,
        magoo=a.magoo,
        signals=a.magoo.signals if a.magoo else a.signals,
        link=a.link,
        reported_usd=amount,
        source=source,
        basis=basis,
        provider_outcome=a.provider_outcome,
        provider_seconds=duration,
        panel_calls=summary.eligible if summary else None,
        panel_priced=summary.metrics["reported_cost_usd"].reported if summary else None,
        tokens=tokens,
        session_tokens=session_tokens,
        session_usd=Decimal(str(session.reported_cost_usd))
        if session and session.reported_cost_usd is not None
        else None,
        conflicting_usd=conflict,
        observed_models=tuple(m.model for m in getattr(details, "models", ())),
        provider=getattr(details, "provider", None),
        reason=reason,
        retry=a.retry,
        unselected=a.id in choices - selected,
    )


def _receipt(
    key: _Key, samples: list[Sample], items: list[Execution], selected: set[str], choices: set[str]
) -> Receipt:
    lines = tuple(_line(a, selected, choices) for a in items)
    direct = [line for line in lines if not line.panel]
    panels = [line for line in lines if line.panel]
    times = [a.started for a in items]
    ends = [a.finished for a in items if a.finished]
    seconds = [line.provider_seconds for line in lines if line.provider_seconds is not None]
    seen = [s.downstream for s in samples if s.downstream]
    return Receipt(
        task=key if isinstance(key, TaskKey) else None,
        pr=key if isinstance(key, PullRequestKey) else None,
        bucket=key if isinstance(key, str) else "assigned",
        runs=len(samples),
        delivered=sum(s.delivered is not None for s in samples),
        draft=sum(bool(s.draft) for s in samples),
        merged=sum(d.state == "merged" for d in seen),
        changed=sum(d.changed_head or d.changed_base for d in seen),
        reworked=sum(any(r.revised for r in s.reviews) for s in samples),
        unknown_outcomes=sum(s.delivered is not None and s.downstream is None for s in samples),
        elapsed_seconds=(max(ends) - min(times)).total_seconds()
        if times and len(ends) == len(times)
        else None,
        provider_seconds=sum(seconds) if seconds else None,
        direct=len(direct),
        direct_priced=sum(line.reported_usd is not None for line in direct),
        panels=len(panels),
        incomplete_panels=sum(bool(line.reason) for line in panels),
        direct_usd=_total(line.reported_usd for line in direct),
        panel_usd=_total(line.reported_usd for line in panels),
        reported_usd=_total(line.reported_usd for line in lines),
        unsuccessful_usd=_total(
            line.reported_usd for line in lines if line.outcome not in ("succeeded", "running")
        ),
        retry_usd=_total(line.reported_usd for line in lines if line.retry),
        unselected_usd=_total(line.reported_usd for line in lines if line.unselected),
        stages={
            name: _total(line.reported_usd for line in lines if line.stage == name)
            for name in sorted({line.stage for line in lines})
        },
        lines=lines,
    )


_DeliveryKey = tuple[date, str, Complexity, str, str, tuple[str, ...], str]


def _deliveries(
    report: Statistics, calls: dict[str, Execution]
) -> tuple[tuple[DeliveryCohort, ...], dict[str, int]]:
    """Compare confirmed deliveries, separately from the attempt-start spending view."""
    grouped: dict[_DeliveryKey, list[tuple[Decimal, float, int, bool]]] = defaultdict(list)
    excluded: Counter[str] = Counter()
    links = Counter(
        key for s in report.samples for key in {calls[k].panel_key or k for k in s.attempts}
    )
    for s in report.samples:
        if not s.delivered or s.draft is not False:
            excluded["draft_or_undelivered"] += 1
            continue
        if s.complexity is None or s.elapsed_seconds is None or not s.attempts:
            excluded["missing_context"] += 1
            continue
        attempts = distinct([calls[k] for k in s.attempts])
        if any(links[a.panel_key or a.id] > 1 for a in attempts):
            excluded["shared"] += 1
            continue
        lines = [_line(a, set(), set()) for a in attempts]
        amounts = [line.reported_usd for line in lines if line.reported_usd is not None]
        if len(amounts) != len(lines) or any(
            line.reason or line.outcome in ("running", "interrupted") for line in lines
        ):
            excluded["incomplete"] += 1
            continue
        bases = {line.basis for line in lines}
        basis = bases.pop()
        if bases or not basis or basis in {"unknown", "mixed"}:
            excluded["unknown_or_mixed_basis"] += 1
            continue
        actors = tuple(
            sorted(
                {
                    line.actor
                    + (
                        " → " + ", ".join(sorted(line.observed_models))
                        if line.observed_models
                        else ""
                    )
                    for line in lines
                }
            )
        )
        if any(
            line.actor == "unknown" or ("/default" in line.actor and not line.observed_models)
            for line in lines
        ):
            excluded["unknown_model"] += 1
            continue
        key: _DeliveryKey = (
            s.delivered.astimezone(UTC).date(),
            s.kind,
            s.complexity,
            s.recipe,
            s.revision,
            actors,
            basis,
        )
        grouped[key].append(
            (
                sum(amounts, Decimal(0)),
                s.elapsed_seconds,
                sum(line.retry for line in lines),
                any(r.revised for r in s.reviews),
            )
        )
    rows = []
    for (day, kind, complexity, recipe, revision, actors, basis), values in sorted(grouped.items()):
        costs = sorted(v[0] for v in values)
        elapsed = sorted(v[1] for v in values)
        p90 = (9 * len(values) - 1) // 10  # nearest rank
        rows.append(
            DeliveryCohort(
                day=day,
                kind=kind,
                complexity=complexity,
                recipe=recipe,
                revision=revision,
                actors=actors,
                basis=basis,
                samples=len(values),
                median_usd=median(costs),
                p90_usd=costs[p90],
                median_seconds=median(elapsed),
                p90_seconds=elapsed[p90],
                retries=sum(v[2] for v in values),
                reworked=sum(v[3] for v in values),
            )
        )
    return tuple(rows), dict(excluded)


def project(report: Statistics, dimension: Literal["task", "pr"]) -> Receipts:
    owners: dict[str, set[_Key]] = defaultdict(set)
    samples: dict[_Key, list[Sample]] = defaultdict(list)
    items: dict[_Key, list[Execution]] = defaultdict(list)
    calls = {a.id: a for a in report.attempts}
    choices: set[str] = set()
    selected: set[str] = set()
    for sample in report.samples:
        key: _Key = (sample.task if dimension == "task" else sample.pr) or "unassigned"
        samples[key].append(sample)
        if sample.selected_alternative:
            selected.add(sample.selected_alternative)
            choices.update(k for k in sample.attempts if calls[k].stage == "alternative")
        for execution in sample.attempts:
            owners[calls[execution].panel_key or execution].add(key)
    for a in distinct(list(report.attempts)):
        links = owners[a.panel_key or a.id]
        items[next(iter(links)) if len(links) == 1 else "shared" if links else "unassigned"].append(
            a
        )
    groups = tuple(
        _receipt(k, samples[k], items[k], selected, choices)
        for k in dict.fromkeys([*samples, *items])
    )
    deliveries, excluded = _deliveries(report, calls)
    return Receipts(
        deliveries=deliveries,
        excluded=excluded,
        dimension=dimension,
        as_of=report.as_of,
        gaps=report.gaps,
        reported_usd=_total(g.reported_usd for g in groups),
        groups=groups,
    )

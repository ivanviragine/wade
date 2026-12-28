"""One cost fold for local task and pull request views."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Literal

from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.outcomes import Execution, Sample, Statistics
from wade.models.receipts import Line, Receipt, Receipts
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
    reason = None
    reading = direct
    if a.fallback and a.fallback.scope == "invocation":
        if (not direct or direct.reported_cost_usd is None) and amount is not None:
            reading = a.fallback
            source = "local"
        elif amount is not None and a.fallback.reported_cost_usd not in (None, cost):
            reason = "Local and shared prices differ. Using the shared reading."
    basis = getattr(getattr(reading, "details", None), "cost_basis", None)
    duration = a.provider_seconds
    tokens = {}
    if direct:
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
            value = getattr(direct, name, getattr(getattr(direct, "details", None), name, None))
            if value is not None:
                tokens[name] = value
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
        reported_usd=amount,
        source=source,
        basis=basis,
        provider_outcome=a.provider_outcome,
        provider_seconds=duration,
        panel_calls=summary.eligible if summary else None,
        panel_priced=summary.metrics["reported_cost_usd"].reported if summary else None,
        tokens=tokens,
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
    return Receipts(
        dimension=dimension,
        as_of=report.as_of,
        gaps=report.gaps,
        reported_usd=_total(g.reported_usd for g in groups),
        groups=groups,
    )

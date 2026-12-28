"""Read-only choices from the same ranked work as today."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from crossby import api
from crossby.models.ai import AIToolID

from wade.models.availability import Availability, Interval, Quota, QuotaWindow, UsageReading
from wade.models.daily import Daily, NextAction, Remaining, Scheduled, TimePlan
from wade.services import availability, personal


def quota(target: str, *, offline: bool, project: str | None = None) -> Quota:
    """Keep model capacity separate from unbound provider observations."""
    name, _, model = target.partition("/")
    try:
        tool = AIToolID(name)
        if not model.strip():
            raise ValueError
    except ValueError:
        raise personal.PersonalError(
            "Use --quota TOOL/MODEL, for example claude/claude-opus-5.5."
        ) from None
    if offline:
        return Quota(target=target, state="offline")
    try:
        root = personal.selection(project).root if project else Path.cwd()
        spec = api.CapacityTarget(tool=tool, model=model, working_dir=root)
        (report,) = api.preview_capacity([spec], estimate_runs=False)
        if report.target != spec:
            raise ValueError
        windows = tuple(
            QuotaWindow(
                name=w.reading.name,
                unlimited=w.reading.unlimited,
                remaining_percent=w.remaining_percent,
                remaining_requests=w.remaining_requests,
                resets_at=w.reading.resets_at,
            )
            for w in report.windows
            if report.status in ("available", "partial")
            and w.account_verified
            and (
                w.reading.unlimited
                or w.remaining_percent is not None
                or w.remaining_requests is not None
            )
        )
        readings = (
            tuple(
                UsageReading(
                    name=item.name, used_percent=item.used_percent, resets_at=item.resets_at
                )
                for item in report.unbound_windows
                if item.used_percent is not None
                and report.status != "stale"
                and report.usage_status in (api.UsageStatus.AVAILABLE, api.UsageStatus.PARTIAL)
            )
            if not windows
            else ()
        )
        return Quota(
            target=target,
            readings=readings,
            state=report.status if windows or report.status == "stale" else "unknown",
            observed_at=report.observed_at,
            windows=windows,
        )
    except Exception:
        # This is an optional capacity probe. Don't echo a provider diagnostic.
        return Quota(target=target, state="unknown")


def next_action(
    view: Daily,
    *,
    repo: str | None = None,
    hours: str = availability.DEFAULT_HOURS,
    minutes: int | None = None,
    free: bool = False,
    offline: bool = False,
    target: str | None = None,
) -> NextAction:
    calendar = availability.read(view.date, hours=hours, offline=offline) if free else None
    if calendar and calendar.state == "current":
        capacity = calendar.blocks[0].minutes if calendar.blocks else 0
        minutes = capacity if minutes is None else min(capacity, minutes)
    candidates = [item for item in view.attention if item.actionable]
    selected = next(
        (
            item
            for item in candidates
            if minutes is None
            or (item.estimate_minutes is not None and item.estimate_minutes <= minutes)
        ),
        None,
    )
    if calendar and calendar.state != "current" and minutes is None:
        selected = None
    project = selected.project if selected else repo
    if project == ".":
        project = None
    return NextAction(
        action=selected,
        coverage=view.coverage,
        minutes=minutes,
        availability=calendar,
        blocked=len(view.attention) - len(candidates),
        unknown_estimates=sum(
            item.estimate_minutes is None and not item.unverified_prerequisites
            for item in candidates
        ),
        unverified_prerequisites=sum(item.unverified_prerequisites for item in candidates),
        quota=quota(target, offline=offline, project=project) if target else None,
    )


def fit(view: Daily, start: date, end: date, calendar: Availability) -> TimePlan:
    """First fit in priority order. Never split an estimate across meetings."""
    free = list(calendar.blocks) if calendar.state == "current" else []
    capacity = sum(item.minutes for item in free) if calendar.state == "current" else None
    demand = 0
    scheduled = []
    remaining = []
    for item in view.attention:
        size = item.estimate_minutes
        if not item.actionable:
            remaining.append(Remaining(action=item, reason="blocked"))
            continue
        if item.unverified_prerequisites:
            remaining.append(Remaining(action=item, reason="unverified prerequisites"))
            continue
        if size is None:
            remaining.append(Remaining(action=item, reason="no estimate for this action"))
            continue
        demand += size
        for i, block in enumerate(free):
            if block.minutes < size:
                continue
            finish = (block.start + timedelta(minutes=size)).astimezone()
            scheduled.append(Scheduled(slot=Interval(start=block.start, end=finish), action=item))
            if finish == block.end:
                free.pop(i)
            else:
                free[i] = Interval(start=finish, end=block.end)
            break
        else:
            remaining.append(
                Remaining(
                    action=item,
                    reason="unknown availability" if capacity is None else "no continuous block",
                )
            )
    return TimePlan(
        start=start,
        end=end,
        coverage=view.coverage,
        availability=calendar,
        available_minutes=capacity,
        requested_minutes=demand,
        overcommitted_minutes=max(0, demand - capacity) if capacity is not None else None,
        scheduled=tuple(sorted(scheduled, key=lambda x: x.slot.start)),
        remaining=tuple(remaining),
    )


def plan(view: Daily, *, week: bool, start: date, hours: str, offline: bool) -> TimePlan:
    try:
        end = start + timedelta(days=6 if week else 0)
        forecast = availability.read(start, week=week, hours=hours, offline=offline)
    except (OSError, OverflowError):
        raise personal.PersonalError("Choose a date within the supported calendar range.") from None
    return fit(view, start, end, forecast)

"""One refresh shares the daily view. Fetch delivery history only on demand."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from crossby.ai_tools import account_usage

from wade.git.checkout import checkout_locations
from wade.models.cockpit import (
    AccountReading,
    Accounts,
    AccountWindow,
    Card,
    Overview,
    Report,
    TokenCount,
    Usage,
    UsageEntry,
)
from wade.models.outcomes import Execution
from wade.services import (
    availability,
    cockpit_actions,
    daily,
    daily_views,
    outcomes,
    personal,
    time_planning,
)


def overview(repo: str | None, *, offline: bool, quota: str | None) -> Overview:
    view = daily.collect(repo, offline=offline)
    earlier = daily_views.earlier_merges(view)
    ranked = {a.work_index: a for a in view.attention if a.work_index is not None}
    # Include observed work without an immediate action after the ranked rows.
    order = dict.fromkeys([*ranked, *range(len(view.work))])
    cards = []
    for index in order:
        work = view.work[index]
        cards.append(
            Card(
                work=work,
                subject=daily_views.subject(work),
                earlier_merge=index in earlier,
                feedback=daily_views.local_feedback(work),
                action=ranked.get(index),
                controls=cockpit_actions.controls(work, offline=offline),
            )
        )
    capacity = (
        time_planning.next_action(view, repo=repo, target=quota, offline=offline).quota
        if quota
        else None
    )
    return Overview(
        day=view.date,
        cards=tuple(cards),
        offline=offline,
        standup=daily_views.standup(view, ()),
        availability=availability.read(view.date, offline=offline),
        quota=capacity,
        refreshed=datetime.now(UTC),
    )


def accounts(*, offline: bool) -> Accounts:
    """Read the same account-wide quota snapshots as `crossby usage` when online."""
    if offline:
        raise personal.PersonalError("Account usage is unavailable offline.")
    readings = account_usage.read_account_usage(account_usage.USAGE_TOOLS)
    return Accounts(
        readings=tuple(
            AccountReading(
                tool=account_usage.usage_tool_name(tool),
                status=reading.status,
                observed_at=reading.observed_at,
                plan=reading.plan,
                windows=tuple(
                    AccountWindow.model_validate(w, from_attributes=True) for w in reading.windows
                ),
                paid_cents=sum(p.used_cents for p in reading.paid_usage)
                if reading.paid_usage
                else None,
            )
            for tool, reading in readings
        )
    )


def _usage(attempts: Iterable[Execution]) -> Usage:
    """Count only explicit invocation counters. Session snapshots can overlap."""
    entries = []
    for attempt in attempts:
        if attempt.source == "panel":
            continue  # External panels report their own subtotals in the delivery totals.
        usage = attempt.usage
        entries.append(
            UsageEntry(
                stage=attempt.stage,
                actor=attempt.actor,
                started=attempt.started,
                outcome=attempt.outcome,
                source=attempt.source,
                scope=usage.scope if usage else None,
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                cached_tokens=usage.cached_tokens if usage else None,
                total_tokens=usage.total_tokens if usage else None,
                premium_requests=usage.premium_requests if usage else None,
                tool_steps=usage.tool_steps if usage else None,
                reported_usd=usage.reported_cost_usd if usage else None,
            )
        )
    calls = [entry for entry in entries if entry.scope == "invocation"]

    def count(values: Iterable[int | None]) -> TokenCount:
        known = [n for n in values if n is not None]
        return TokenCount(tokens=sum(known) if known else None, reported=len(known))

    return Usage(
        entries=tuple(sorted(entries, key=lambda e: e.started, reverse=True)),
        invocations=len(calls),
        sessions=sum(e.scope == "session" for e in entries),
        input=count(e.input_tokens for e in calls),
        output=count(e.output_tokens for e in calls),
        cached=count(e.cached_tokens for e in calls),
        total=count(e.total_tokens for e in calls),
    )


def report(view: Overview, alias: str) -> Report:
    """Scope the history to a registered source in the current view, never a browser path."""
    if not any(
        source.project == alias and source.source == "local" and source.state == "current"
        for source in view.standup.coverage
    ):
        raise personal.PersonalError("Refresh this repository first.")
    project = personal.by_alias(alias)
    if checkout_locations(project.root) != (project.root, project.common_dir):
        raise personal.PersonalError("Repository moved. Check its registration.")
    data = outcomes.collect(str(project.root), offline=view.offline)
    visible = {
        row.delivery.run_id
        for card in view.cards
        for row in card.work.local
        if row.project == alias and row.delivery
    }
    attempts = {a.id: a for a in data.attempts}
    runs = [s for s in data.samples if s.id in visible]
    return Report(
        project=alias,
        at=data.as_of,
        totals=data.totals,
        usage=_usage(attempts.values()),
        run_usage={s.id: _usage(attempts[key] for key in s.attempts) for s in runs},
        reviews={s.id: s.reviews for s in runs},
        gaps=data.gaps,
    )

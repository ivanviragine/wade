"""One refresh shares the daily view. Fetch delivery history only on demand."""

from __future__ import annotations

from datetime import UTC, datetime

from wade.git.checkout import checkout_locations
from wade.models.cockpit import Card, Overview, Report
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
    return Report(
        project=alias,
        at=data.as_of,
        totals=data.totals,
        reviews={s.id: s.reviews for s in data.samples if s.id in visible},
        gaps=data.gaps,
    )

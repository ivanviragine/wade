"""Where each piece of work stands on Today, from the facts that Today already read."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from wade.models.cockpit import Group
from wade.models.daily import Action, LocalWork, Work
from wade.models.run import Run
from wade.models.steps import Step
from wade.services import daily_delivery
from wade.services.delivery import records, steps

# Reasons that only the developer can clear. Everything else can continue or wait by itself.
_YOURS = (
    *("checks", "feedback", "review", "merge", "continue"),
    *("link", "due", "status", "follow_up"),
)


def _touched(row: LocalWork) -> bool:
    return bool(
        row.checkpoint
        or row.delivery
        or row.started_at
        or row.events
        or (row.snapshot and row.snapshot.changes)
    )


def group(work: Work, action: Action | None, *, ended: bool) -> Group:
    """The one list on Today that this work belongs to."""
    if ended:
        return "earlier"
    moves_itself = bool(
        action and action.kind == "status" and work.status_mode == "automatic"
    )  # WADE makes this move without the developer.
    if action and action.actionable and action.kind in _YOURS and not moves_itself:
        return "you"
    if any(row.delivery and row.delivery.terminal for row in work.local):
        return "working"
    open_pulls = [pull for pull in work.pulls if pull.state in ("draft", "ready")]
    if open_pulls:
        mine = work.task or work.local or any(p.author or p.requested for p in open_pulls)
        return "started" if mine else "others"
    if work.pulls and not action:
        return "done"
    if any(_touched(row) for row in work.local):
        return "started"
    if work.task:
        return "done" if work.task.closed else "quiet" if work.task.assigned is False else "todo"
    if work.commits:  # Commits that no PR has yet still need one, unless their checkout is gone.
        return "started" if work.local else "done"
    return "quiet"


def track(work: Work, history: Callable[[Path], list[Run]]) -> tuple[Step, ...]:
    """The stages of one delivery or PR. Several PRs have no common place to show.

    `history` reads a repository's runs. Today asks for many deliveries, so it keeps the answer.
    """
    pull = work.pulls[0] if len(work.pulls) == 1 else None
    refused = bool(pull and daily_delivery.refused(work, pull))
    delivered = [row for row in work.local if row.delivery]
    if len(delivered) == 1 and not work.uncertain:
        [row] = delivered
        assert row.delivery
        try:
            saved = history(row.location.common_dir)
        except records.DeliveryError:
            return ()
        run = next((run for run in saved if run.id == row.delivery.run_id), None)
        if not run:
            return ()
        same = pull if pull and row.delivery.matches_pr(pull) else None
        try:
            left = bool(same and same.state == "merged" and steps.leftover(run, saved))
        except records.DeliveryError:
            left = True  # A comparison was moved by hand. Its own page says so.
        return steps.overview(
            run, same, work.waiting_for, mergeable=work.mergeable, refused=refused, left=left
        )
    if not pull:
        return ()
    return steps.overview(None, pull, work.waiting_for, mergeable=work.mergeable, refused=refused)

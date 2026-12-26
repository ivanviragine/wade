"""Map project stages and event destinations without contacting a tracker."""

from __future__ import annotations

from wade.models.config import ProviderID, StatusEvent, Tracker

EVENT_STAGE: dict[StatusEvent, str] = {
    "started": "in_progress",
    "ready": "in_review",
    "draft": "in_progress",
    "merged": "done",
}
DEFAULT_NAMES = {
    "todo": ("To Do", "Open", "Backlog"),
    "in_progress": ("In Progress",),
    "in_review": ("In Review",),
    "blocked": ("Blocked",),
    "done": ("Done", "Closed"),
}


def status_names(tracker: Tracker) -> dict[str, tuple[str, ...]]:
    if tracker.name == ProviderID.MARKDOWN:
        return {"todo": ("open",), "in_progress": ("in_progress",), "done": ("closed",)}
    if tracker.name != ProviderID.CLICKUP and not tracker.status_board:
        return {"todo": ("open",), "done": ("closed",)}
    names: dict[str, tuple[str, ...]] = DEFAULT_NAMES.copy()
    if tracker.status_board:
        names["todo"] = ("Todo", *names["todo"])
    names.update(tracker.status_aliases.items())
    if tracker.status_board:
        names["done"] = (*names["done"], "closed")
    for event, rule in tracker.status_rules.items():
        # A merge can hand off to QA. Only the explicit done aliases mean done.
        if event != "merged" and rule.status:
            stage = EVENT_STAGE[event]
            names[stage] = (*names[stage], rule.status)
    return names


def meaning(tracker: Tracker, status: str) -> str | None:
    states = [
        k
        for k, options in status_names(tracker).items()
        if status.casefold() in {name.casefold() for name in options}
    ]
    if len(states) > 1:
        raise ValueError(
            f"Ambiguous status {status!r} maps to {', '.join(states)}. Check status_aliases."
        )
    return states[0] if states else None


def validate_mapping(tracker: Tracker) -> None:
    """Catch ambiguous edits even when no event rule refers to the conflicting name."""
    assigned: dict[str, str] = {}
    for stage, names in status_names(tracker).items():
        for name in names:
            previous = assigned.setdefault(name.casefold(), stage)
            if previous != stage:
                raise ValueError(f"Ambiguous status {name!r} maps to {previous} and {stage}.")


def destination(tracker: Tracker, event: StatusEvent) -> str | None:
    rule = tracker.rule(event)
    if rule.mode == "off":
        return None
    if tracker.name == ProviderID.GITHUB and event == "merged":
        return "closed"
    if tracker.name != ProviderID.CLICKUP and not tracker.status_board and event != "merged":
        return None
    status = rule.status or status_names(tracker)[EVENT_STAGE[event]][0]
    stage = meaning(tracker, status)
    if event == "merged" and stage in ("todo", "blocked"):
        raise ValueError("Choose a completion or handoff status for merged work.")
    return status


def validate_rules(tracker: Tracker) -> None:
    """Flag conflicting event destinations at setup, before any work starts."""
    if tracker.status_rules:
        for event, rule in tracker.status_rules.items():
            if rule.status:
                meaning(tracker, rule.status)
            destination(tracker, event)

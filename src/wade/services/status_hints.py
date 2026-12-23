"""Remember the latest verified suggestion locally. Hooks never contact a provider."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel

from wade.config.status import meaning
from wade.models.config import ProviderID, Tracker
from wade.models.continuity import TaskKey
from wade.models.daily import TaskFact, Work
from wade.models.run import Run, StatusAction
from wade.services import associations
from wade.services.daily_views import transition
from wade.utils import safe_state
from wade.utils.filelock import file_lock

RECEIPTS = ("status", "writes")


def action_file(owner: str, event: str, target: str) -> str:
    # Two approved events may intentionally share a destination.
    name = f"{event}:{target}"
    return owner + "-" + hashlib.sha256(name.encode()).hexdigest() + ".json"


def personal_event(work: Work) -> str:
    """An edit or refresh isn't a new start. A new PR head is new work."""
    assert work.task
    source: tuple[object, ...]
    if work.pulls:
        pull = work.pulls[0]
        source = (pull.key, pull.node_id, pull.head, pull.base)
    else:
        source = tuple((w.location.common_dir, w.location.branch, w.linked_at) for w in work.local)
    data = repr((work.task.key, source)).encode()
    return "personal-" + hashlib.sha256(data).hexdigest()


def used(work: Work, event: str, target: str) -> bool:
    name = action_file(personal_event(work), event, target)
    return safe_state.read_state_file(Path.home(), RECEIPTS, name) is not None


def pending(run: Run, action: StatusAction) -> bool:
    """A late PR event may use an unspent, explicitly approved launch choice."""
    return (
        action in run.status_actions
        and any(a.action == "launch" and action in a.status_actions for a in run.approvals)
        and not safe_state.read_state_file(
            Path.home(), RECEIPTS, action_file(run.id, action.when, action.status)
        )
    )


class Notice(BaseModel):
    observed: AwareDatetime
    mismatch: str | None
    stage: str | None = None
    pr: int | None = None
    declined: bool = False
    until: AwareDatetime | None = None

    def visible(self, now: datetime) -> bool:
        return not self.declined and (self.until is None or self.until <= now)


def _digest(task: TaskFact, target: str | None, pr: int | None) -> str | None:
    if not target:
        return None
    closing = task.key.provider == ProviderID.GITHUB and target == "closed"
    current = task.status if closing else task.current_status
    return hashlib.sha256(repr((current, target, pr)).encode()).hexdigest()


def _notice(common: Path, key: TaskKey) -> tuple[tuple[str, ...], str]:
    folder = ("personal", "hints", associations.project_id(common))
    name = hashlib.sha256(key.model_dump_json().encode()).hexdigest() + ".json"
    return folder, name


def latest(common: Path, key: TaskKey) -> Notice | None:
    folder, name = _notice(common, key)
    raw = safe_state.read_state_file(Path.home(), folder, name)
    return Notice.model_validate_json(raw) if raw else None


def _remember(
    common: Path,
    task: TaskFact,
    status: str | None,
    *,
    stage: str | None = None,
    pr: int | None = None,
    decline: bool = False,
    snooze: bool = False,
) -> bool:
    folder, name = _notice(common, task.key)
    home = Path.home()
    with file_lock(home / ".wade" / Path(*folder) / name, create_parent=False):
        old = latest(common, task.key)
        current = Notice(
            observed=task.observed_at, mismatch=_digest(task, status, pr), stage=stage, pr=pr
        )
        if decline or snooze:
            if not old or old.mismatch != current.mismatch:
                raise ValueError("The suggestion changed. Check wade status before hiding it.")
            current = old
            current.declined = decline
            current.until = datetime.now(UTC) + timedelta(days=1) if snooze else None
        elif old and old.observed > current.observed:
            current = old
        elif old and old.mismatch == current.mismatch:
            current.declined = old.declined
            current.until = old.until
        if not safe_state.atomic_write_state_file(
            home, folder, name, current.model_dump_json().encode()
        ):
            raise ValueError("Could not remember this status suggestion.")
        return current.visible(datetime.now(UTC))


def observe(
    common: Path,
    task: TaskFact,
    tracker: Tracker,
    status: str | None,
    *,
    allow_edits: bool = False,
    pr: int | None = None,
) -> bool:
    """A later offline edit can make a clean pending checkout actionable."""
    if (
        tracker.status_board
        and not task.closed
        and not status
        and (not task.board or not task.board.writable)
    ):
        # An unavailable board cannot tell us that a dismissed move changed.
        return False
    stage = meaning(tracker, task.current_status)
    if not status and allow_edits and stage == "todo":
        status = transition(task, tracker, "started")
    if task.closed or task.blocked is not False:
        stage = None
    return _remember(common, task, status, stage=stage, pr=pr)


def suspend(common: Path, task: TaskFact, pr: int) -> None:
    """A fresh but conflicting PR observation retires yesterday's suggestion."""
    _remember(common, task, None, pr=pr)


def snooze(common: Path, task: TaskFact, status: str, pr: int | None) -> None:
    _remember(common, task, status, snooze=True, pr=pr)


def decline(common: Path, task: TaskFact, status: str, pr: int | None) -> None:
    _remember(common, task, status, decline=True, pr=pr)

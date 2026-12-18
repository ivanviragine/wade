"""Remember the latest verified suggestion locally. Hooks never contact a provider."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel

from wade.models.config import Tracker
from wade.models.continuity import TaskKey
from wade.models.daily import TaskFact
from wade.services import associations
from wade.services.daily_views import meaning, transition
from wade.utils import safe_state
from wade.utils.filelock import file_lock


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
    return hashlib.sha256(repr((task.status, target, pr)).encode()).hexdigest()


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
    stage = meaning(tracker, task.status)
    if not status and allow_edits and stage == "todo":
        status = transition(task, tracker, "in_progress")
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

"""One local hint per project, task and status transition. Never contact a provider."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel

from wade.models.activity import Location, Registration
from wade.models.config import ProviderID, Tracker
from wade.models.continuity import TaskKey
from wade.models.daily import TaskFact
from wade.services import associations
from wade.services.daily_views import meaning, transition
from wade.utils import safe_state
from wade.utils.filelock import file_lock


class Notice(BaseModel):
    observed: AwareDatetime
    mismatch: str | None
    hinted: bool = False
    declined: bool = False
    until: AwareDatetime | None = None

    def visible(self) -> bool:
        return not self.declined and (self.until is None or self.until <= datetime.now(UTC))


def _digest(task: TaskFact, target: str | None) -> str | None:
    if not target:
        return None
    return hashlib.sha256(repr((task.status, target)).encode()).hexdigest()


def _notice(common: Path, key: TaskKey) -> tuple[tuple[str, ...], str]:
    folder = ("personal", "hints", associations.project_id(common))
    name = hashlib.sha256(key.model_dump_json().encode()).hexdigest() + ".json"
    return folder, name


def _remember(
    common: Path,
    task: TaskFact,
    status: str | None,
    *,
    hint: bool = False,
    decline: bool = False,
    snooze: bool = False,
) -> bool:
    folder, name = _notice(common, task.key)
    home = Path.home()
    with file_lock(home / ".wade" / Path(*folder) / name, create_parent=False):
        raw = safe_state.read_state_file(home, folder, name)
        old = Notice.model_validate_json(raw) if raw else None
        current = Notice(observed=task.observed_at, mismatch=_digest(task, status))
        if old and (hint or old.observed > current.observed):
            current = old
        elif old and old.mismatch == current.mismatch:
            current.hinted = old.hinted
            current.declined = old.declined
            current.until = old.until
        if hint:
            if current.hinted or not current.visible() or current.mismatch is None:
                return False
            current.hinted = True
        if (decline or snooze) and current.mismatch == _digest(task, status):
            current.declined = decline
            current.until = datetime.now(UTC) + timedelta(days=1) if snooze else None
        if not safe_state.atomic_write_state_file(
            home, folder, name, current.model_dump_json().encode()
        ):
            raise ValueError("Could not remember this status suggestion.")
        return current.visible()


def observe(
    common: Path, task: TaskFact, tracker: Tracker, status: str | None, *, allow_edits: bool = False
) -> bool:
    """A later offline edit can make a clean pending checkout actionable."""
    if not status and allow_edits and meaning(tracker, task.status) == "todo":
        status = transition(task, tracker, "in_progress")
    return _remember(common, task, status)


def snooze(common: Path, task: TaskFact, status: str) -> None:
    _remember(common, task, status, snooze=True)


def decline(common: Path, task: TaskFact, status: str) -> None:
    _remember(common, task, status, decline=True)


def edit(project: Registration, location: Location) -> str | None:
    link = associations.read(location)
    if not link or not link.task or link.task.key.provider != ProviderID.CLICKUP:
        return None
    task = link.task
    # Only use the link observation until the first refresh. The marker from
    # a newer tracker read always wins, including a block or completed move.
    if _remember(project.common_dir, task, None, hint=True):
        return "Check the linked task status with wade today --repo ."
    return None

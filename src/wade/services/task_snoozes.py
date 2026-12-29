"""Local Tasks visibility. No tracker writes or changes to reminders."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.models.cockpit_tasks import Snoozes
from wade.services import personal, project_tasks
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_FILE = "task-snoozes.json"


def _scope(source: project_tasks.Project) -> str:
    tracker = source.config.provider
    parts = (
        str(source.checkout.common_dir),
        tracker.name,
        source.scope,
        tracker.settings.get("list_id", ""),
    )
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def _load(today: date) -> dict[str, dict[str, date]]:
    try:
        raw = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, _FILE)
        saved = Snoozes.model_validate_json(raw)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return {}
        raise ConfigError("Cannot read personal task snoozes.") from None
    except ValidationError:
        raise ConfigError("Check the format of your personal task-snoozes.json.") from None
    return {
        key: active
        for key, dates in saved.dates.items()
        if (active := {task: until for task, until in dates.items() if today < until})
    }


def active(source: project_tasks.Project) -> dict[str, date]:
    return _load(date.today()).get(_scope(source), {})


def change(source: project_tasks.Project, task: str, days: int) -> date | None:
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    with file_lock(path, create_parent=False):
        today = date.today()
        dates = _load(today)
        scope = dates.setdefault(_scope(source), {})
        if days:
            scope[task] = today + timedelta(days=days)
        else:
            scope.pop(task, None)
        raw = Snoozes(dates=dates).model_dump_json().encode()
        if not safe_state.atomic_write_state_file(Path.home(), personal.PERSONAL, _FILE, raw):
            raise ConfigError("Cannot save personal task snoozes.")
        return scope.get(task)

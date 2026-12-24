"""One local association per branch in a physical checkout, independent of parking."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from wade.models.activity import Exclusions, Location
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, TaskKey, WorkLinks
from wade.models.daily import Association, TaskFact
from wade.utils import safe_state
from wade.utils.filelock import file_lock

if TYPE_CHECKING:
    from wade.models.recipe import Preview


class AssociationError(ValueError):
    """The existing association cannot be safely read or replaced."""


def project_id(common: Path) -> str:
    return hashlib.sha256(bytes(common)).hexdigest()


def filename(place: Location | Checkout) -> str:
    ref = "head:" + (place.head or "") if place.branch is None else "ref:" + place.branch
    return hashlib.sha256(bytes(place.path) + b"\0" + ref.encode()).hexdigest() + ".json"


def _folder(common: Path) -> tuple[str, ...]:
    return ("personal", "links", project_id(common))


def read(place: Checkout | Location) -> Association | None:
    return _read(place.common_dir, filename(place))


def saved_links(common: Path, *, notices: list[str] | None = None) -> Iterator[Association]:
    """Only tolerate gaps when callers don't need every link to enforce exclusions."""
    try:
        names = safe_state.list_state_files_strict(Path.home(), _folder(common))
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return
        if notices is not None:
            notices.append("could not read saved links")
            return
        raise AssociationError("Cannot verify local links.") from exc
    for name in names:
        if name.endswith(".json"):
            try:
                value = _read(common, name)
            except AssociationError:
                if notices is None:
                    raise
                if "unreadable local link" not in notices:
                    notices.append("unreadable local link")
                continue
            if value:
                yield value


def _read(common: Path, name: str) -> Association | None:
    try:
        data = safe_state.read_state_file_strict(Path.home(), _folder(common), name)
        value = Association.model_validate_json(data)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise AssociationError("Cannot read this local link.") from exc
    except ValueError:
        raise AssociationError("Cannot read this local link. The record was preserved.") from None
    saved = value.checkout
    if saved.common_dir != common or filename(saved) != name:
        raise AssociationError("This link belongs to another checkout.")
    return value


def replace(before: Association | None, after: Association) -> None:
    place = after.checkout
    folder, name = _folder(place.common_dir), filename(place)
    with file_lock(Path.home() / ".wade" / Path(*folder) / name, create_parent=False):
        if read(place) != before:
            raise AssociationError("The local link changed. Repeat the command.")
        if not safe_state.atomic_write_state_file(
            Path.home(), folder, name, after.model_dump_json().encode()
        ):
            raise AssociationError("Cannot save the local link.")


def withheld(common: Path, key: TaskKey, *, update: bool | None = None) -> bool:
    """Remember a moved task without storing a private title or changing a run."""
    folder = ("personal", "withheld", project_id(common))
    name = hashlib.sha256(key.model_dump_json().encode()).hexdigest()
    home = Path.home()
    try:
        safe_state.read_state_file_strict(home, folder, name)
        present = True
    except safe_state.StateFileError as exc:
        if not isinstance(exc.__cause__, FileNotFoundError):
            raise AssociationError("Cannot verify task exclusions.") from exc
        present = False
    if update is None or update == present:
        return present
    ok = (
        safe_state.atomic_write_state_file(home, folder, name, b"excluded")
        if update
        else safe_state.delete_state_file(home, folder, name)
    )
    if not ok:
        raise AssociationError("Cannot refresh task exclusions.")
    return update


def permitted(task: TaskFact | Preview, rules: Exclusions) -> bool:
    return allowed(task.key, task.custom_id, task.list_id, rules)


def allowed(key: TaskKey, custom_id: str | None, list_id: str | None, rules: Exclusions) -> bool:
    if key.task_id in rules.tasks or custom_id in rules.tasks:
        return False
    if key.provider == ProviderID.CLICKUP and rules.lists:
        return list_id is not None and list_id not in rules.lists
    return True


def current(place: Checkout) -> Association | None:
    value = read(place)
    if value and value.checkout.repository == place.repository:
        return value
    return None


def links(place: Checkout, existing: WorkLinks, *, saved_at: datetime | None = None) -> WorkLinks:
    value = current(place)
    if not value:
        return existing
    task = value.task.key if value.task else None
    prior = value.earlier_handoff
    pr = prior.pr if prior and prior.saved_at == saved_at else value.pr
    if existing.task and task and existing.task != task:
        return existing
    if existing.pr and pr and existing.pr != pr:
        return existing
    return WorkLinks(task=existing.task or task, pr=existing.pr or pr)

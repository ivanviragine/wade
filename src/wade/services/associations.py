"""One local association per branch in a physical checkout, independent of parking."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path

from wade.models.activity import Exclusions, Location
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, WorkLinks
from wade.models.daily import Association, TaskFact
from wade.utils import safe_state
from wade.utils.filelock import file_lock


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


def saved_links(common: Path) -> Iterator[Association]:
    """Include links on branches no longer checked out, for exclusion checks."""
    try:
        names = safe_state.list_state_files_strict(Path.home(), _folder(common))
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return
        raise AssociationError("Cannot verify local links.") from exc
    for name in names:
        if name.endswith(".json"):
            value = _read(common, name)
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


def permitted(task: TaskFact, rules: Exclusions) -> bool:
    if task.key.task_id in rules.tasks or task.custom_id in rules.tasks:
        return False
    if task.key.provider == ProviderID.CLICKUP and rules.lists:
        return task.list_id is not None and task.list_id not in rules.lists
    return True


def current(place: Checkout) -> Association | None:
    value = read(place)
    if value and value.checkout.repository == place.repository:
        return value
    return None


def links(place: Checkout, existing: WorkLinks) -> WorkLinks:
    value = current(place)
    if not value:
        return existing
    task = value.task.key if value.task else None
    if existing.task and task and existing.task != task:
        return existing
    if existing.pr and value.pr and existing.pr != value.pr:
        return existing
    return WorkLinks(task=existing.task or task, pr=existing.pr or value.pr)

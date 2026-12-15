"""Park and inspect local work. Never switch branches, run tools or write to a tracker."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from wade.git.checkout import snapshot
from wade.git.repo import GitError, main_checkout_root
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import (
    Checkout,
    Checkpoint,
    Recovery,
    Snapshot,
    TaskKey,
    WorkLinks,
)
from wade.utils import safe_state
from wade.utils.task_identity import validate_task_id


class ContinuityError(ValueError):
    """No safe checkpoint could be saved or selected."""


def _snapshot(path: Path) -> Snapshot:
    try:
        return snapshot(path)
    except GitError as exc:
        raise ContinuityError(str(exc)) from exc


def task_key(checkout: Checkout, provider: ProviderConfig, task_id: str) -> TaskKey:
    """Qualify a provider's exact ID without making a network request."""
    if provider.name == ProviderID.GITHUB:
        scope = checkout.repository
    elif provider.name == ProviderID.CLICKUP:
        scope = provider.settings.get("team_id")
    else:
        file = Path(provider.settings.get("path", "ISSUES.md")).expanduser()
        scope = str((main_checkout_root(checkout.path) / file).resolve())
    if not scope:
        raise ContinuityError(f"Missing repository or account for {provider.name}.")
    return TaskKey(provider=provider.name, scope=scope, task_id=validate_task_id(task_id))


def _directory(common_dir: Path) -> tuple[str, ...]:
    return ("personal", "checkpoints", hashlib.sha256(bytes(common_dir)).hexdigest())


def _filename(checkout: Checkout) -> str:
    # Use the commit on detached HEAD so unrelated detached checkouts never collide.
    ref = "head:" + (checkout.head or "") if checkout.branch is None else "ref:" + checkout.branch
    key = bytes(checkout.path) + b"\0" + ref.encode()
    return hashlib.sha256(key).hexdigest() + ".json"


def _read(common_dir: Path, name: str) -> Checkpoint:
    data = safe_state.read_state_file(Path.home(), _directory(common_dir), name)
    try:
        saved = Checkpoint.model_validate_json(data or b"")
    except ValidationError:
        raise ContinuityError(f"Cannot read checkpoint {name}. The file was preserved.") from None
    checkout = saved.snapshot.checkout
    if checkout.common_dir != common_dir or _filename(checkout) != name:
        raise ContinuityError(f"Checkpoint {name} belongs to a different checkout.")
    return saved


def _names(directory: tuple[str, ...]) -> tuple[str, ...]:
    try:
        return safe_state.list_state_files_strict(Path.home(), directory)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return ()
        raise ContinuityError("Cannot read the private checkpoint directory.") from exc


def checkpoints(common_dir: Path) -> list[Checkpoint]:
    records = [
        _read(common_dir, name) for name in _names(_directory(common_dir)) if name.endswith(".json")
    ]
    return sorted(records, key=lambda item: item.saved_at, reverse=True)


def park(
    path: Path,
    *,
    next_action: str | None = None,
    links: WorkLinks | None = None,
    last_check: str | None = None,
) -> Checkpoint:
    """Replace only this branch's checkpoint. Verified links come from WADE services."""
    state = _snapshot(path)
    checkout = state.checkout
    directory = _directory(checkout.common_dir)
    name = _filename(checkout)
    if name in _names(directory):
        previous = _read(checkout.common_dir, name)
        if previous.snapshot.checkout.repository == checkout.repository:
            if links is None:
                links = previous.links
            if next_action is None:
                next_action = previous.next_action
            if last_check is None and previous.snapshot.checkout.head == checkout.head:
                last_check = previous.last_check
    links = links or WorkLinks()
    if links.pr and links.pr.repository != checkout.repository:
        raise ContinuityError("The linked PR belongs to a different repository.")
    task = links.task
    if task and task.provider == ProviderID.GITHUB and task.scope != checkout.repository:
        raise ContinuityError("The linked issue belongs to a different repository.")
    saved = Checkpoint(
        snapshot=state,
        links=links,
        saved_at=datetime.now(UTC),
        next_action=next_action,
        last_check=last_check,
    )
    if not safe_state.atomic_write_state_file(
        Path.home(), directory, name, saved.model_dump_json().encode()
    ):
        raise ContinuityError("Could not save the private checkpoint. Your edits are intact.")
    return saved


def resume(
    path: Path,
    *,
    task_id: str | None = None,
    pr: int | None = None,
    branch: str | None = None,
    provider: ProviderConfig | None = None,
    exact_checkout: bool = False,
) -> Recovery:
    """Select a saved checkpoint without guessing from branch names or numeric IDs."""
    if task_id is not None and pr is not None:
        raise ContinuityError("Choose a task ID or --pr, not both.")
    state = _snapshot(path)
    here = state.checkout
    scoped_task = task_key(here, provider, task_id) if task_id and provider else None
    choices = []
    for item in checkpoints(here.common_dir):
        saved = item.snapshot.checkout
        if exact_checkout and saved.path != here.path:
            continue
        if branch is not None and (saved.branch or saved.head) != branch:
            continue
        if task_id is not None:
            task = item.links.task
            if task is None or task.task_id != task_id or (scoped_task and task != scoped_task):
                continue
            if task.provider == ProviderID.GITHUB and task.scope != here.repository:
                continue
        if pr is not None:
            link = item.links.pr
            if not link or link.repository != here.repository or link.number != pr:
                continue
        choices.append(item)
    if not choices:
        raise ContinuityError("No matching checkpoint. Use wade park to save local work.")
    if task_id is None and pr is None and branch is None:
        local = [c for c in choices if _filename(c.snapshot.checkout) == _filename(here)]
        choices = local or choices
    if len(choices) > 1:
        matches = (item.snapshot.checkout for item in choices)
        options = "\n".join(f"  {str(c.path)!r}  {c.branch or c.head}" for c in matches)
        raise ContinuityError(f"Choose a checkout with --repo PATH or --branch NAME:\n{options}")

    checkpoint = choices[0]
    old = checkpoint.snapshot.checkout
    try:
        current = state if old.path == here.path else snapshot(old.path)
    except GitError:
        current = None
    if current is None or (current.checkout.common_dir, current.checkout.path) != (
        old.common_dir,
        old.path,
    ):
        return Recovery(
            checkpoint=checkpoint,
            current=None,
            notices=("Saved checkout is missing or has been replaced. Check its location.",),
        )

    live = current.checkout
    notices = []
    if live.repository != old.repository:
        notices.append("The repository remote changed. Verify links before continuing.")
    if live.branch != old.branch:
        notices.append(f"Now on {live.branch or 'detached HEAD'}. No branch was switched.")
    if live.head != old.head:
        notices.append(f"HEAD moved to {live.head or 'an unborn branch'}.")
    if current.changes != checkpoint.snapshot.changes:
        notices.append("The changed paths or staging state differ from the checkpoint.")
    return Recovery(checkpoint=checkpoint, current=current, notices=tuple(notices))

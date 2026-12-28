"""Park and inspect local work. Never switch branches, run tools or write to a tracker."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from wade.config.loader import CONFIG_FILENAME, ConfigError, is_delivery_file
from wade.config.recipes import parse_settings
from wade.git import candidate
from wade.git.checkout import checkpoint_root, primary_checkout, snapshot
from wade.git.repo import GitError
from wade.models.activity import Location
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import (
    Checkout,
    Checkpoint,
    Recovery,
    Snapshot,
    TaskKey,
    WorkLinks,
)
from wade.services import associations, personal, repo_groups
from wade.services.associations import filename as _filename
from wade.utils import safe_state
from wade.utils.task_identity import TaskIdentityError, validate_task_id

if TYPE_CHECKING:
    from wade.models.run import Run


class ContinuityError(ValueError):
    """No safe checkpoint could be saved or selected."""


class NoCheckpointError(ContinuityError):
    """A verified empty lookup may be a planned draft without a writer."""


class _ExcludedBranchError(ContinuityError):
    """Do not return a previously saved handoff on an excluded branch."""


def resume_target(repo: str | None) -> tuple[Path, bool]:
    """An alias selects all linked worktrees. A path narrows the selection."""
    if repo is None:
        return Path.cwd(), False
    try:
        if repo_groups.is_repository_reference(repo):
            return personal.selection(repo).root, False
        project = next((p for p in personal.registry().projects if p.alias == repo), None)
    except personal.PersonalError as exc:
        raise ContinuityError(str(exc)) from exc
    return (project.root, False) if project else (Path(repo), True)


def _visible(state: Snapshot) -> Snapshot:
    try:
        project = personal.registration(state.checkout.common_dir)
        if project:
            rules = personal.exclusions(project)
        else:
            rules = personal.project_exclusions(checkpoint_root(state.checkout))
        if not personal.observes(state.checkout, rules):
            raise _ExcludedBranchError("This branch is excluded from personal tracking.")
        return personal.visible_snapshot(state, rules)
    except (GitError, personal.PersonalError, associations.AssociationError) as exc:
        raise ContinuityError(str(exc)) from exc


def _snapshot(path: Path) -> Snapshot:
    try:
        return snapshot(path)
    except GitError as exc:
        raise ContinuityError(str(exc)) from exc


def task_scope(checkout: Checkout, provider: ProviderConfig) -> str:
    """Resolve the tracker before a new task has an identity."""
    if provider.name == ProviderID.GITHUB:
        scope = checkout.repository
    elif provider.name == ProviderID.CLICKUP:
        scope = provider.settings.get("team_id")
    else:
        configured = provider.settings.get("path", "ISSUES.md")
        if not configured.strip():
            raise ContinuityError("Provide the path to the Markdown tasks file.")
        file = Path(configured).expanduser()
        scope = str((primary_checkout(checkout.path) / file).resolve())
    if not scope or not scope.strip():
        raise ContinuityError(f"Missing repository or account for {provider.name}.")
    return scope


def task_key(checkout: Checkout, provider: ProviderConfig, task_id: str) -> TaskKey:
    """Qualify a provider's exact ID without making a network request."""
    return TaskKey(
        provider=provider.name,
        scope=task_scope(checkout, provider),
        task_id=validate_task_id(task_id),
    )


def _task_selector(
    checkout: Checkout, task_id: str, provider: ProviderConfig | None
) -> TaskKey | None:
    """Apply the configured tracker scope when available, even inside a linked checkout."""
    try:
        validate_task_id(task_id)
        if provider is None:
            project = personal.registration(checkout.common_dir)
            if project:
                provider = personal.tracker(project)
        if provider is None:
            config = primary_checkout(checkout.path) / CONFIG_FILENAME
            if not config.is_file() or not is_delivery_file(config):
                return None
            provider = parse_settings(config.read_bytes()).provider
        return task_key(checkout, provider, task_id)
    except TaskIdentityError as exc:
        raise ContinuityError(str(exc)) from exc
    except (GitError, ConfigError, OSError, ValueError, RuntimeError) as exc:
        raise ContinuityError(
            "Cannot verify the configured task scope. Check your settings or resume by branch."
        ) from exc


def _directory(common_dir: Path) -> tuple[str, ...]:
    return ("personal", "checkpoints", associations.project_id(common_dir))


def _read(common_dir: Path, name: str) -> Checkpoint:
    data = safe_state.read_state_file(Path.home(), _directory(common_dir), name)
    try:
        saved = Checkpoint.model_validate_json(data or b"")
    except ValidationError:
        file = Path.home() / ".wade" / Path(*_directory(common_dir)) / name
        raise ContinuityError(f"Cannot read checkpoint {file}. The file was preserved.") from None
    checkout = saved.snapshot.checkout
    if checkout.common_dir != common_dir or _filename(checkout) != name:
        raise ContinuityError(f"Checkpoint {name} belongs to a different checkout.")
    return saved


def _with_links(saved: Checkpoint) -> Checkpoint:
    """Overlay personal links for display without freezing them into a checkpoint."""
    try:
        links = associations.links(saved.snapshot.checkout, saved.links, saved_at=saved.saved_at)
    except associations.AssociationError as exc:
        raise ContinuityError(str(exc)) from exc
    return saved.model_copy(update={"links": links})


def checkpoint_present(checkout: Checkout | Location) -> bool:
    """Cleanup protects even a damaged or excluded checkpoint at this location."""
    return _filename(checkout) in _names(_directory(checkout.common_dir))


def has_checkpoint(checkout: Checkout) -> bool:
    """Session start already knows the visible checkout. Read its record only."""
    try:
        saved = _read(checkout.common_dir, _filename(checkout))
    except ContinuityError:
        return False
    return saved.snapshot.checkout.repository == checkout.repository


def _matches_work(saved: Checkpoint, repository: str | None, links: WorkLinks) -> bool:
    # The run can acquire its first PR after parking.
    return (
        saved.snapshot.checkout.repository == repository
        and saved.links.task == links.task
        and (saved.links.pr is None or saved.links.pr == links.pr)
    )


def managed_checkpoint(run: Run, *, notices: list[str] | None = None) -> Checkpoint | None:
    """A personal note belongs to one delivery, even if a later run reuses its branch."""
    place = Location(common_dir=run.common, path=run.checkout, branch=run.branch)
    try:
        if not checkpoint_present(place):
            return None
        saved = _read(run.common, _filename(place))
        links = WorkLinks(task=run.preview.key, pr=run.pr)
        if not _matches_work(saved, run.repository, links):
            return None
        visible = _visible(saved.snapshot)
        if saved.delivery_id != run.id:
            if saved.delivery_id is None and notices is not None:
                notices.append("A local checkpoint exists without a verified link to this run.")
            return None
        return saved.model_copy(update={"snapshot": visible})
    except _ExcludedBranchError:
        return None
    except ContinuityError as exc:
        # A damaged personal checkpoint must not block inspection of the run.
        if notices is not None:
            notices.append(str(exc))
        return None


def _names(directory: tuple[str, ...]) -> tuple[str, ...]:
    try:
        return safe_state.list_state_files_strict(Path.home(), directory)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return ()
        raise ContinuityError("Cannot read the private checkpoint directory.") from exc


def checkpoints(common_dir: Path, *, notices: list[str] | None = None) -> list[Checkpoint]:
    records = []
    for name in _names(_directory(common_dir)):
        if not name.endswith(".json"):
            continue
        try:
            saved = _with_links(_read(common_dir, name))
            records.append(saved.model_copy(update={"snapshot": _visible(saved.snapshot)}))
        except _ExcludedBranchError:
            continue
        except ContinuityError as exc:
            if notices is None:
                raise
            notices.append(str(exc))
    return sorted(records, key=lambda item: item.saved_at, reverse=True)


def has_work_link(checkout: Checkout) -> bool:
    """Unlink leaves an empty record. A delivery owns its checkout independently."""
    from wade.services.delivery import records

    if associations.links(checkout, WorkLinks()) != WorkLinks():
        return True
    return any(
        run.checkout == checkout.path and run.branch == checkout.branch
        for run in records.history(checkout.common_dir)
    )


def _checkpoint_json(saved: Checkpoint) -> str:
    # Keep ordinary and imported handoffs independent of delivery metadata.
    omitted = {"delivery_id", "automatic_step"} if saved.delivery_id is None else None
    return saved.model_dump_json(exclude=omitted)


def import_checkpoint(saved: Checkpoint) -> None:
    """Add an observation without replacing a local handoff or creating links."""
    checkout = saved.snapshot.checkout
    if (
        saved.imported_from != "dale"
        or saved.delivery_id is not None
        or saved.automatic_step
        or saved.links != WorkLinks()
        or saved.last_check
        or has_work_link(checkout)
    ):
        raise ContinuityError("An imported checkpoint cannot set task, PR or check evidence.")
    text = _checkpoint_json(saved)
    if len(
        text.encode()
    ) > safe_state.MAX_STATE_FILE_BYTES or not safe_state.exclusive_write_state_file(
        Path.home(), _directory(checkout.common_dir), _filename(checkout), text
    ):
        raise ContinuityError("Cannot add this checkpoint. Existing work is unchanged.")


def _published_here(run: Run, checkout: Checkout) -> bool:
    """A reused branch or a different personal task starts a separate handoff."""
    if not run.pr or not run.publication.delivered or run.head != checkout.head:
        return False
    try:
        if candidate.inspect(run).checkout != checkout:
            return False
    except GitError:
        return False
    link = associations.current(checkout)
    return not link or (
        (not link.task or link.task.key == run.preview.key) and (not link.pr or link.pr == run.pr)
    )


def park(
    path: Path,
    *,
    next_action: str | None = None,
    links: WorkLinks | None = None,
    delivery: Run | None = None,
    last_check: str | None = None,
) -> Checkpoint:
    """Replace only this branch's checkpoint. Verified links come from WADE services."""
    state = _visible(_snapshot(path))
    checkout = state.checkout
    delivery_id = fallback_action = None
    if delivery and (delivery.phase != "published" or _published_here(delivery, checkout)):
        delivery_id = delivery.id
        links = WorkLinks(task=delivery.preview.key, pr=delivery.pr)
        if delivery.phase != "published":
            fallback_action = delivery.next_action or (
                delivery.reply.message if delivery.reply else delivery.phase
            )
    directory = _directory(checkout.common_dir)
    name = _filename(checkout)
    if name in _names(directory):
        previous = _read(checkout.common_dir, name)
        same_work = previous.delivery_id == delivery_id and (
            delivery_id is None
            or (links is not None and _matches_work(previous, checkout.repository, links))
        )
        if next_action is None and same_work and not previous.automatic_step:
            next_action = previous.next_action
        if same_work and previous.snapshot.checkout.repository == checkout.repository:
            if links is None:
                links = previous.links
            # Git path/status pairs cannot establish that two dirty files match.
            if last_check is None and not state.changes and state == previous.snapshot:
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
        delivery_id=delivery_id,
        automatic_step=next_action is None and fallback_action is not None,
        saved_at=datetime.now(UTC),
        next_action=next_action if next_action is not None else fallback_action,
        last_check=last_check,
    )
    # Generated output can dwarf the handoff. Preserve the note and path count
    # even when listing every dirty path would exceed the private store limit.
    data = _checkpoint_json(saved).encode()
    while len(data) > safe_state.MAX_STATE_FILE_BYTES and saved.snapshot.changes:
        keep = len(saved.snapshot.changes) // 2
        partial = Snapshot(
            checkout=checkout,
            changes=state.changes[:keep],
            omitted_paths=len(state.changes) - keep,
        )
        saved = saved.model_copy(update={"snapshot": partial})
        data = _checkpoint_json(saved).encode()
    resolved = _with_links(saved)
    if not safe_state.atomic_write_state_file(Path.home(), directory, name, data):
        raise ContinuityError("Could not save the private checkpoint. Your edits are intact.")
    return resolved


def changes_differ(saved: Checkpoint, current: Snapshot) -> bool:
    previous = saved.snapshot
    if len(current.changes) != len(previous.changes) + previous.omitted_paths:
        return True
    if not saved.imported_from:
        return current.changes[: len(previous.changes)] != previous.changes

    # Compare only the staging information that DALE observed.
    def bucket(status: str) -> str:
        if status == "??":
            return "untracked"
        if status.startswith("."):
            return "unstaged"
        return "staged" if status.endswith(".") else "staged + unstaged"

    now = {item.path: bucket(item.status) for item in current.changes}
    return any(now.get(item.path) != item.status for item in previous.changes)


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
    # A removed worktree can still be selected by its saved path from a
    # sibling. Only search the current repository and require an exact match.
    missing = exact_checkout and not path.exists()
    state = _snapshot(Path.cwd() if missing else path)
    here = state.checkout
    selected_path = path.resolve() if missing else here.path
    scoped_task = _task_selector(here, task_id, provider) if task_id is not None else None
    choices = []
    notices: list[str] = []
    for item in checkpoints(here.common_dir, notices=notices):
        saved = item.snapshot.checkout
        if exact_checkout and saved.path != selected_path:
            continue
        if branch is not None and (saved.branch or saved.head) != branch:
            continue
        if task_id is not None:
            task = item.links.task
            if task is None:
                continue
            if task.task_id != task_id:
                link_record = associations.current(saved)
                if (
                    not link_record
                    or not link_record.task
                    or link_record.task.key != task
                    or link_record.task.custom_id != task_id
                ):
                    continue
            if scoped_task and (task.provider, task.scope) != (
                scoped_task.provider,
                scoped_task.scope,
            ):
                continue
            if task.provider == ProviderID.GITHUB and task.scope != here.repository:
                continue
        if pr is not None:
            link = item.links.pr
            if not link or link.repository != here.repository or link.number != pr:
                continue
        choices.append(item)
    if not choices:
        if notices:
            raise ContinuityError("\n".join(notices))
        raise NoCheckpointError("No matching checkpoint. Use wade park to save local work.")
    if task_id is None and pr is None and branch is None:
        local = [c for c in choices if _filename(c.snapshot.checkout) == _filename(here)]
        if not local and notices:
            raise ContinuityError("\n".join(notices))
        choices = local or choices
    if len(choices) > 1:
        matches = (item.snapshot.checkout for item in choices)
        options = "\n".join(f"  {str(c.path)!r}  {c.branch or c.head}" for c in matches)
        raise ContinuityError(f"Choose a checkout with --repo PATH or --branch NAME:\n{options}")

    checkpoint = choices[0]
    old = checkpoint.snapshot.checkout
    try:
        current = _visible(state if old.path == here.path else snapshot(old.path))
    except _ExcludedBranchError:
        notices.append("The current branch is excluded from personal tracking.")
        return Recovery(checkpoint=checkpoint, current=None, notices=tuple(notices))
    except GitError as exc:
        current = None
        if old.path.exists():
            notices.append(str(exc))
    if current is None or (current.checkout.common_dir, current.checkout.path) != (
        old.common_dir,
        old.path,
    ):
        return Recovery(
            checkpoint=checkpoint,
            current=None,
            notices=(*notices, "Saved checkout is missing or unreadable. Check its location."),
        )

    live = current.checkout
    if live.repository != old.repository:
        notices.append("The repository remote changed. Verify links before continuing.")
    if live.branch != old.branch:
        notices.append(f"Now on {live.branch or 'detached HEAD'}. No branch was switched.")
    if live.head != old.head:
        notices.append(f"HEAD moved to {live.head or 'an unborn branch'}.")
    if checkpoint.snapshot.omitted_paths:
        notices.append(f"{checkpoint.snapshot.omitted_paths} paths omitted when parking.")
    if changes_differ(checkpoint, current):
        notices.append("The changed paths or staging state differ from the checkpoint.")
    return Recovery(checkpoint=checkpoint, current=current, notices=tuple(notices))

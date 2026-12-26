"""Private, daily activity. Git results retain their original times and identity."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wade.git.activity import local_history, locate, worktree_paths
from wade.git.repo import GitError
from wade.models.activity import Evidence, Exclusions, ImportReport, Location, Registration
from wade.services.associations import filename
from wade.services.personal import (
    PERSONAL,
    PersonalError,
    by_alias,
    exclusions,
    included,
    observes,
    registry,
)
from wade.utils import safe_state
from wade.utils.filelock import file_lock


def _bucket(common: Path, at: datetime) -> tuple[str, ...]:
    project = hashlib.sha256(bytes(common)).hexdigest()
    return (*PERSONAL, "activity", project, at.astimezone(UTC).date().isoformat())


def _name(event: Evidence, call: str = "") -> str:
    if event.kind == "commit":
        # The same change can be reachable from several local branches.
        key = "git:" + str(event.location.head)
    elif event.dale:
        key = "dale:" + event.dale.id
    else:
        # Without a call ID, retain one observation per identical path set
        # and branch for this session/day. Never persist a raw host payload.
        key = event.model_dump_json(exclude={"at", "dale"}) + "\0" + call
    return hashlib.sha256(key.encode()).hexdigest() + ".json"


def visible_event(event: Evidence, rules: Exclusions) -> Evidence | None:
    return _visible_paths(event, rules) if observes(event.location, rules) else None


def _visible_paths(event: Evidence, rules: Exclusions) -> Evidence | None:
    if event.dale and not event.location.branch and (rules.branches or rules.tasks or rules.lists):
        return None
    paths = tuple(p for p in event.paths if included(p, rules))
    if event.paths and not paths:
        return None
    # A vendor import can exceed the private file limit. Apply the same
    # bound in a preview as in a real import, preserving attribution.
    item = event.model_copy(update={"paths": paths})
    if len(item.model_dump_json().encode()) > safe_state.MAX_STATE_FILE_BYTES:
        item = item.model_copy(update={"paths": paths[:10], "partial": True})
        while item.paths and len(item.model_dump_json().encode()) > safe_state.MAX_STATE_FILE_BYTES:
            item = item.model_copy(update={"paths": item.paths[:-1]})
    return item


def record(event: Evidence, *, call: str = "", dry_run: bool = False) -> bool:
    """Readers see complete records even if a hook exits in the middle of writing."""
    folder = _bucket(event.location.common_dir, event.at)
    name = _name(event, call)
    if safe_state.read_state_file(Path.home(), folder, name) is not None:
        return False
    content = event.model_dump_json()
    if len(content.encode()) > safe_state.MAX_STATE_FILE_BYTES:
        raise PersonalError("Activity is too large to record. Check the project's exclusions.")
    if dry_run:
        return True
    day = Path.home() / ".wade" / Path(*folder)
    with file_lock(day, create_parent=False, resolve_path=False):
        if safe_state.read_state_file(Path.home(), folder, name) is not None:
            return False
        if not safe_state.atomic_write_state_file(Path.home(), folder, name, content.encode()):
            raise PersonalError("Cannot save activity. Check ~/.wade/personal.")
    return True


def history(
    project: Registration,
    since: datetime,
    until: datetime | None = None,
    *,
    notices: list[str] | None = None,
) -> list[Evidence]:
    """Apply current privacy rules again to previously captured observations."""
    rules = exclusions(project)
    until = until or datetime.now(UTC)
    cursor = since.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    records = []
    allowed: dict[str, bool] = {}
    while cursor <= until:
        folder = _bucket(project.common_dir, cursor)
        cursor += timedelta(days=1)
        try:
            names = safe_state.list_state_files_strict(Path.home(), folder)
        except safe_state.StateFileError as exc:
            if isinstance(exc.__cause__, FileNotFoundError):
                continue
            message = f"{project.alias} · cannot read local activity on {folder[-1]}."
            if notices is None:
                raise PersonalError(message) from exc
            notices.append(message)
            continue
        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                event = Evidence.model_validate_json(
                    safe_state.read_state_file(Path.home(), folder, name) or b""
                )
            except ValueError:
                message = f"{project.alias} · incomplete local activity on {folder[-1]}."
                if notices is None:
                    raise PersonalError(message) from None
                if message not in notices:
                    notices.append(message)
                continue
            if event.location.common_dir == project.common_dir and since <= event.at <= until:
                location = event.location
                key = filename(location)
                if key not in allowed:
                    allowed[key] = observes(location, rules)
                if allowed[key] and (item := _visible_paths(event, rules)):
                    records.append(item)
    return sorted(records, key=lambda e: e.at)


def reconcile(
    location: Location,
    rules: Exclusions,
    since: datetime,
    *,
    dry_run: bool = False,
    include_existing: bool = False,
) -> list[Evidence]:
    """Stop needs attributable commits even if another reader already recorded them."""
    if not observes(location, rules):
        return []
    changes = []
    for event in local_history(location, since):
        # All commits here came from the same checked branch. A detached HEAD
        # uses the exact commit as its association key.
        item = _visible_paths(event, rules) if location.branch else visible_event(event, rules)
        if item and (record(item, dry_run=dry_run) or include_existing):
            changes.append(item)
    return changes


def sync(*, alias: str | None, days: int, dry_run: bool) -> ImportReport:
    state = registry()
    projects = (by_alias(alias, state),) if alias is not None else state.projects
    since = datetime.now(UTC) - timedelta(days=days)
    notices: list[str] = []
    events: dict[tuple[Path, str | None], Evidence] = {}
    for project in projects:
        try:
            rules = exclusions(project)
            roots = worktree_paths(project.root, project.common_dir)
        except (PersonalError, GitError, OSError) as exc:
            notices.append(str(exc))
            continue
        for root in roots:
            try:
                location = locate(root, (project,))
                if (
                    not location
                    or location.path != root
                    or location.common_dir != project.common_dir
                ):
                    raise PersonalError("One worktree is unavailable.")
                for item in reconcile(location, rules, since, dry_run=dry_run):
                    events.setdefault((project.common_dir, item.location.head), item)
            except (ValueError, GitError, OSError) as exc:
                notices.append(f"{project.alias} · {exc}")
    return ImportReport(
        events=tuple(sorted(events.values(), key=lambda e: e.at)),
        notices=tuple(dict.fromkeys(notices)),
        dry_run=dry_run,
    )

"""Find repositories on this computer and register the ones a developer picks, all at once."""

from __future__ import annotations

import os
import re
import shlex
import sys
import time
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from wade.config.loader import ConfigError
from wade.git.checkout import (
    checkout_locations,
    origin_repository,
    primary_checkout,
)
from wade.git.repo import GitError
from wade.models.activity import PersonalChange, Registry
from wade.models.cockpit_launch import Ready
from wade.models.cockpit_projects import (
    AddOperation,
    AddRepositories,
    Candidate,
    Discovery,
    NewRepository,
    Pick,
    RepositorySettings,
)
from wade.models.job import Fact
from wade.services import (
    approval,
    briefing,
    cockpit_settings,
    jobs,
    personal,
    registration,
    repo_groups,
)
from wade.utils import safe_state

_MOST = 200  # Repositories in one answer.
_SELECTION_BYTES = 512 * 1024
_SECONDS = 8.0
_CHECKING = 30.0  # For those that someone picked, however busy this computer is.
# macOS asks for permission before a program may look inside these. A click here must not.
_ASKS = {"Desktop", "Documents", "Downloads", "Library", "Movies", "Music", "Pictures", "Public"}
_CHANGED = "These folders or your registrations changed. Look for repositories again."


def _shown(path: Path) -> str:
    home = Path.home().resolve()
    return str(Path("~") / path.relative_to(home)) if path.is_relative_to(home) else str(path)


def _alias(root: Path, taken: Collection[str]) -> str:
    """Its folder's name. Two folders with one name still need two aliases."""
    name = re.sub(r"[^a-zA-Z0-9_.-]+", "-", root.name).strip("-_.") or "repository"
    used, tries = {alias.casefold() for alias in taken}, 1
    alias = name
    while alias.casefold() in used:
        tries += 1
        alias = f"{name}-{tries}"
    return alias


def mark(root: Path, common: Path) -> str:
    """This repository in this place. Another clone can take the same folder later."""
    folder, git_dir = root.stat(), common.stat()
    return briefing.digest(
        root, common, folder.st_dev, folder.st_ino, git_dir.st_dev, git_dir.st_ino
    )


def _candidates(
    folders: Iterable[Path], state: Registry, end: float | None = None
) -> tuple[tuple[Candidate, ...], bool]:
    """Git answers where each one lives. WADE itself opens nothing in them."""
    seen = {p.common_dir for p in state.projects}
    taken = {p.alias for p in state.projects}
    found: list[Candidate] = []
    end = end or time.monotonic() + _SECONDS
    for folder in folders:
        if len(found) == _MOST or time.monotonic() > end:
            return tuple(found), True
        try:
            # A linked worktree stands for its repository, which can be somewhere else.
            root, common = checkout_locations(primary_checkout(folder, end=end), end=end)
            if common in seen:
                continue
            identity = mark(root, common)
        except (GitError, OSError, RuntimeError, ValueError):
            continue
        seen.add(common)
        alias = _alias(root, taken)
        taken.add(alias)
        found.append(
            Candidate(root=root, common=common, mark=identity, alias=alias, shown=_shown(root))
        )
    return tuple(found), False


def _children(parent: Path, end: float) -> list[Path]:
    """What can be a repository, as far as the time allows."""
    skip = _ASKS if sys.platform == "darwin" and parent == Path.home().resolve() else set()
    found = []
    with os.scandir(parent) as entries:
        for entry in entries:
            if time.monotonic() >= end:
                break
            if entry.name.startswith(".") or entry.name in skip:
                continue
            with suppress(OSError):  # One folder that cannot be read hides only itself.
                # A clone has a folder there, a linked worktree and a submodule have a file.
                if not entry.is_symlink() and Path(entry.path, ".git").exists():
                    found.append(Path(entry.path))
    return sorted(found)


def find() -> Discovery:
    """One level below the folders that hold repositories already. Never the whole computer."""
    end = time.monotonic() + _SECONDS
    state = personal.registry()
    here = cockpit_settings.opened(end=end)
    roots = [p.root for p in state.projects] + ([here[0]] if here else [])
    parents = {root.parent for root in roots} - {Path(root.anchor) for root in roots}
    if sys.platform == "darwin":
        private = tuple(Path.home().resolve() / name for name in _ASKS)
        parents = {
            parent for parent in parents if not any(parent.is_relative_to(p) for p in private)
        }
    looked: list[Path] = []
    incomplete = False

    def rows() -> Iterator[Path]:
        nonlocal incomplete
        for parent in sorted(parents):
            now = time.monotonic()
            if now > end:
                return
            scanning = now + (end - now) / 2
            try:
                children = _children(parent, scanning)
            except OSError:
                incomplete = True
                continue
            incomplete |= time.monotonic() >= scanning
            looked.append(parent)
            yield from children

    found, more = _candidates(rows(), state, end)
    return Discovery(
        found=tuple(sorted(found, key=lambda c: (c.root.parent, c.alias.casefold()))),
        looked=tuple(_shown(parent) for parent in looked),
        more=more or incomplete or time.monotonic() > end,
    )


def look(text: str) -> Discovery:
    """One folder that the developer names."""
    end = time.monotonic() + _SECONDS
    try:
        folder = Path(text.strip()).expanduser()
        if not folder.is_absolute():
            raise ConfigError("Write the whole path, such as ~/code/api.")
        root, common = checkout_locations(primary_checkout(folder, end=end), end=end)
    except (GitError, OSError, ValueError, RuntimeError) as exc:
        if isinstance(exc, ConfigError):
            raise
        if time.monotonic() > end:
            raise ConfigError("Git took too long in this folder. Try again.") from None
        raise ConfigError("There is no Git repository in this folder.") from None
    state = personal.registry()
    if known := personal.registration(common, state):
        raise ConfigError(f"This one is registered already, as {known.alias}.")
    try:
        identity = mark(root, common)
    except OSError:
        raise ConfigError(_CHANGED) from None
    alias = _alias(root, {project.alias for project in state.projects})
    return Discovery(
        found=(Candidate(root=root, common=common, mark=identity, alias=alias, shown=_shown(root)),)
    )


def ready(request: AddRepositories) -> Ready:
    """Bind the click to these exact repositories. The one approval comes in the action."""
    end = time.monotonic() + _CHECKING
    picked = [pick.root for pick in request.repositories]
    known, _ = _candidates(picked, personal.registry(), end)
    if time.monotonic() >= end:
        raise ConfigError("Repository validation took too long. Try a smaller selection.")
    if [(c.root, c.mark) for c in known] != [(p.root, p.mark) for p in request.repositories]:
        raise ConfigError(_CHANGED)
    if request.project:
        repo_groups.find(request.project)
    # Report a name that is taken before asking for approval.
    registration.add_all(
        [(pick.root, pick.alias) for pick in request.repositories],
        hooks=request.hooks,
        chat_tasks=request.chat_tasks,
        end=end,
    )
    home = Path.home()
    op = AddOperation(
        root=home,
        common_dir=home,
        repositories=tuple(
            NewRepository(root=pick.root, common_dir=found.common, alias=pick.alias, mark=pick.mark)
            for pick, found in zip(request.repositories, known, strict=True)
        ),
        hooks=request.hooks,
        chat_tasks=request.chat_tasks,
        project=request.project,
    )
    return Ready(
        request=op,
        label="Add repositories",
        subject="Repository setup",
        command=_command([sys.executable, "-I", "-m", "wade"], request),
    )


def _command(prefix: list[str], request: AddRepositories) -> str:
    args = [*prefix, "repo", "add-selection"]
    payload = request.model_dump_json()
    if len(payload.encode()) < 32 * 1024:
        return shlex.join([*args, payload])
    # Use a separate file descriptor so the confirmation still reads the terminal.
    return (
        shlex.join([*args, "--selection-fd", "3"])
        + " 3<<'WADE_SELECTION'\n"
        + payload
        + "\nWADE_SELECTION"
    )


def continue_in_terminal(
    text: str | None, show: Callable[[tuple[Fact, ...]], None], *, selection_fd: int | None = None
) -> str:
    """Use the same exact selection, validation and approval as the browser action."""
    try:
        if text is None and selection_fd is not None and selection_fd >= 3:
            with os.fdopen(selection_fd, "rb", closefd=False) as stream:
                data = stream.read(_SELECTION_BYTES + 1)
        elif selection_fd is None and text is not None:
            data = text.encode()
        else:
            raise ValueError("Choose one selection.")
        if len(data) > _SELECTION_BYTES:
            raise ValueError("The selection is too large.")
        request = AddRepositories.model_validate_json(data)
    except (OSError, ValueError):
        raise ConfigError("Copy the repository selection again from WADE.") from None
    op = ready(request).request
    assert isinstance(op, AddOperation)
    return perform(op, show=show)


def _verify(op: AddOperation, end: float) -> None:
    """Another repository can stand in one of these folders by now."""
    for repo in op.repositories:
        cockpit_settings.verify(repo.root, repo.common_dir, end=end)
        if mark(repo.root, repo.common_dir) != repo.mark:
            raise ConfigError(_CHANGED)
    if time.monotonic() >= end:
        raise ConfigError("Repository validation took too long. Try a smaller selection.")


def _preview(
    change: PersonalChange,
    folders: frozenset[Path],
    end: float,
    *,
    recheck: Callable[[], None] | None = None,
) -> tuple[tuple[str, ...], dict[str, RepositorySettings]]:
    selected = [project for project in change.after.projects if project.common_dir in folders]
    if recheck:
        recheck()
    stamps = {project.alias: personal.settings_stamp(project) for project in selected}
    origins = {p.alias: origin_repository(p.root, end=end) for p in selected}
    settings = {}
    for project in selected:
        origin = origins[project.alias]
        tracker, exclusions = personal.effective_settings(project, origin)
        settings[project.alias] = RepositorySettings(
            origin=origin, tracker=tracker, exclude=exclusions
        )
    setup = registration.describe(
        change,
        only=folders,
        end=end,
        trackers={project.common_dir: settings[project.alias].tracker for project in selected},
    )
    for alias, value in settings.items():
        if value.origin:
            setup.append(f"  {alias} origin · {value.origin}")
        if value.tracker and (board := value.tracker.status_board):
            host = board.hostname or "github.com"
            setup.append(
                f"  {alias} status board · {host}/{board.owner} #{board.number}, "
                f"field {board.field}"
            )
        for kind, entries in value.exclude.model_dump(exclude_defaults=True).items():
            setup.append(f"  {alias} excluded {kind} · {', '.join(entries)}")
    try:
        current = {project.alias: personal.settings_stamp(project) for project in selected}
    except (OSError, personal.PersonalError):
        raise ConfigError(_CHANGED) from None
    if current != stamps:
        raise ConfigError("Repository settings changed. Review the selection again.")
    if time.monotonic() >= end:
        raise ConfigError("Repository validation took too long. Try a smaller selection.")
    return tuple(setup), settings


def perform(op: AddOperation, *, show: Callable[[tuple[Fact, ...]], None] | None = None) -> str:
    """What the preview shows is all that the approval covers."""
    end = time.monotonic() + _CHECKING
    group = repo_groups.find(op.project) if op.project else None
    _verify(op, end)
    change = registration.add_all(
        [(repo.root, repo.alias) for repo in op.repositories],
        hooks=op.hooks,
        chat_tasks=op.chat_tasks,
        end=end,
    )
    mine = frozenset(repo.common_dir for repo in op.repositories)
    added = {p.common_dir for p in change.after.projects} - {
        p.common_dir for p in change.before.projects
    }
    if added != mine:
        raise ConfigError(_CHANGED)
    published = change.after.model_copy(update={"installed": change.before.installed})
    if any(
        len(registry.model_dump_json().encode()) > safe_state.MAX_STATE_FILE_BYTES
        for registry in (published, change.after)
    ):
        raise ConfigError("This selection exceeds the registry size limit. Choose a smaller batch.")
    count = "1 repository" if len(mine) == 1 else f"{len(mine)} repositories"
    preview = _preview(change, mine, end)
    facts = [Fact(label="Setup", value="\n".join(preview[0]))]
    if group:
        facts.insert(0, Fact(label="Project", value=group.name))
    (show or jobs.show)(tuple(facts))
    request = AddRepositories(
        action="add",
        repositories=tuple(
            Pick(root=repo.root, alias=repo.alias, mark=repo.mark) for repo in op.repositories
        ),
        hooks=op.hooks,
        chat_tasks=op.chat_tasks,
        project=op.project,
    )
    command = _command(["wade"], request)
    if not approval.confirm_action(f"Add {count} to WADE?", command):
        raise jobs.DeclinedError("Cancelled. Nothing was registered.")
    end = time.monotonic() + _CHECKING

    def verify() -> None:
        _verify(op, end)
        if _preview(change, mine, end, recheck=lambda: _verify(op, end)) != preview:
            raise ConfigError("Repository settings changed. Review the selection again.")
        if any(mark(repo.root, repo.common_dir) != repo.mark for repo in op.repositories):
            raise ConfigError(_CHANGED)

    notices = registration.apply(
        change, command=[], confirm=False, group=group, report_coverage_failure=True, verify=verify
    )
    return "\n".join(
        (f"Added {count}. Reload your tools.", *(f"Coverage · {notice}" for notice in notices))
    )

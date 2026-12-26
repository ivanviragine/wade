"""Group registered repositories into projects and find out which ones a view covers."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from pathlib import Path

from pydantic import ValidationError

from wade.models.activity import Registration, Registry
from wade.models.repo_groups import (
    COLORS,
    UNGROUPED,
    Color,
    Group,
    GroupList,
    Groups,
    GroupView,
    Scope,
)
from wade.services import personal
from wade.services.personal import PersonalError
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_FILE = "projects.json"
_SHOWN = f"~/.wade/personal/{_FILE}"
_LIST = "Run wade project list."
_LOOSE = (UNGROUPED, "no project")


def load() -> Groups:
    """Apart from the registry, which older installations read and which needs an approval."""
    try:
        data = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, _FILE)
        return Groups.model_validate_json(data)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return Groups()
        raise PersonalError(f"Cannot read your projects in {_SHOWN}.") from exc
    except ValidationError:
        raise PersonalError(
            f"Invalid projects in {_SHOWN}. The file was preserved. Fix or remove it."
        ) from None


def _lock() -> AbstractContextManager[None]:
    """One change or one reading at a time, between a page and every terminal.

    A registration changes under its own lock and takes this one inside, so never wait for that
    lock while holding this. The path stays as written: a link to another file is refused when
    it is read, and must not borrow that file's lock before. The state layer creates private
    folders itself.
    """
    path = Path.home() / ".wade" / Path(*personal.PERSONAL) / _FILE
    return file_lock(path, create_parent=False, resolve_path=False)


def _change(edit: Callable[[Groups], Iterable[Group]]) -> Groups:
    with _lock():
        before = load()
        try:
            after = Groups.model_validate(
                {"projects": [g.model_dump() for g in edit(before)]}, strict=False
            )
        except ValidationError as exc:
            reason = str(exc.errors()[0]["msg"]).removeprefix("Value error, ")
            raise PersonalError(reason) from None
        if after != before and not safe_state.atomic_write_state_file(
            Path.home(), personal.PERSONAL, _FILE, after.model_dump_json().encode()
        ):
            raise PersonalError(f"Cannot save {_SHOWN}.")
    return after


def _match(state: Groups, name: str) -> Group:
    wanted = " ".join(name.split()).casefold()
    for group in state.projects:
        if group.name.casefold() == wanted:
            return group
    for group in state.projects:
        if group.id == name:
            return group
    raise PersonalError(f"Unknown project {name!r}. {_LIST}")


def key(name: str) -> str:
    """What stays the same when a project gets another name."""
    if name.casefold() in _LOOSE:
        return UNGROUPED
    return find(name).id


def find(name: str) -> Group:
    return _match(load(), name)


def create(name: str, repos: Iterable[Registration] = (), color: Color | None = None) -> Group:
    identifier = secrets.token_hex(6)

    def edit(state: Groups) -> tuple[Group, ...]:
        used = [g.color for g in state.projects]
        free: Color = min(COLORS, key=used.count)
        # Everything is validated together below, with the names that exist by now.
        new = Group.model_construct(
            id=identifier, name=name, color=color or free, repositories=_registered(repos)
        )
        return (*state.projects, new)

    return _match(_change(edit), identifier)


def _registered(repos: Iterable[Registration]) -> tuple[Path, ...]:
    """Called under the lock. Unregistering clears projects last, so it cannot miss this."""
    known = {(p.alias, p.common_dir) for p in personal.registry().projects}
    for project in (repos := tuple(repos)):
        if (project.alias, project.common_dir) not in known:
            raise PersonalError(f"Unknown repository {project.alias!r}. Run wade repo list.")
    return tuple(p.common_dir for p in repos)


def _update(name: str, edit: Callable[[Group], dict[str, object]]) -> Group:
    found = ""

    def replace(state: Groups) -> tuple[Group, ...]:
        nonlocal found
        target = _match(state, name)
        found = target.id
        return tuple(
            g.model_copy(update=edit(g)) if g.id == target.id else g for g in state.projects
        )

    return _match(_change(replace), found)


def add(name: str, repos: Iterable[Registration]) -> Group:
    return _update(name, lambda g: {"repositories": (*g.repositories, *_registered(repos))})


def remove(name: str, repos: Iterable[Registration]) -> Group:
    """Out of this project only. The repositories stay registered."""

    def edit(group: Group) -> dict[str, object]:
        gone = set(_registered(repos))
        return {"repositories": tuple(p for p in group.repositories if p not in gone)}

    return _update(name, edit)


def rename(name: str, new: str) -> Group:
    return _update(name, lambda _: {"name": new})


def recolor(name: str, color: Color) -> Group:
    return _update(name, lambda _: {"color": color})


def delete(name: str) -> Group:
    """Its repositories, their history and their other projects stay."""
    gone: list[Group] = []

    def edit(state: Groups) -> tuple[Group, ...]:
        gone.append(_match(state, name))
        return tuple(g for g in state.projects if g.id != gone[0].id)

    _change(edit)
    return gone[0]


def forget(folders: Iterable[Path]) -> None:
    """A repository that leaves WADE also leaves its projects, for when it comes back."""
    gone = set(folders)
    if not gone:
        return
    # Always under the lock, so it waits for someone who is adding one of them right now.
    _change(
        lambda state: (
            g.model_copy(update={"repositories": tuple(p for p in g.repositories if p not in gone)})
            for g in state.projects
        )
    )


def members(group: Group, projects: Iterable[Registration]) -> tuple[Registration, ...]:
    """In the developer's order. A repository that is not registered now has no work to show."""
    known = {p.common_dir: p for p in projects}
    return tuple(known[path] for path in group.repositories if path in known)


def _snapshot() -> tuple[Registry, Groups]:
    """Both files as they were at one moment.

    A repository clears its projects under this lock, after it leaves and before it comes back.
    So no membership here is older than its registration.
    """
    with _lock():
        return personal.registry(), load()


def listed() -> GroupList:
    registry, state = _snapshot()
    projects = registry.projects
    return GroupList(
        projects=tuple(
            GroupView(
                id=g.id,
                name=g.name,
                color=g.color,
                repositories=tuple(p.alias for p in members(g, projects)),
            )
            for g in state.projects
        ),
        ungrouped=tuple(p.alias for p in _ungrouped(projects, state)),
    )


def _ungrouped(projects: tuple[Registration, ...], state: Groups) -> tuple[Registration, ...]:
    grouped = {path for g in state.projects for path in g.repositories}
    return tuple(p for p in projects if p.common_dir not in grouped)


def select(scope: Scope | str | None) -> tuple[Registry, tuple[Registration, ...]]:
    """The registry and the repositories of one view in it. A string is one alias.

    Nothing unknown or empty ever widens to all of them.
    """
    if isinstance(scope, str):
        scope = Scope(repo=scope)
    if scope is None or scope.project is None:
        # A damaged list of projects stops only what needs it.
        registry = personal.registry()
        if scope is None or scope.repo is None:
            return registry, registry.projects
        return registry, (personal.selection(scope.repo, registry),)
    registry, groups = _snapshot()
    if scope.project.casefold() in _LOOSE:
        return registry, _ungrouped(registry.projects, groups)
    return registry, members(_match(groups, scope.project), registry.projects)


def covered(scope: Scope | str | None) -> tuple[Registration, ...]:
    return select(scope)[1]

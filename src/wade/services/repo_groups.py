"""Group registered repositories into projects and find out which ones a view covers."""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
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
_MARKED = re.compile(r"([a-f0-9]{12}|none)\.([a-f0-9]{8})")
_REPOSITORY_MARK = re.compile(r"repo\.([a-f0-9]{8})")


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


@contextmanager
def _lock(*, blocking: bool = True) -> Iterator[None]:
    """One change or one reading at a time, between a page and every terminal.

    A registration changes under its own lock and takes this one inside, so never wait for that
    lock while holding this. The path stays as written: a link to another file is refused when
    it is read, and must not borrow that file's lock before. The state layer creates private
    folders itself.
    """
    home = Path.home()
    legacy = home / ".wade" / Path(*personal.PERSONAL) / _FILE
    with ExitStack() as held:
        held.enter_context(
            file_lock(legacy, create_parent=False, resolve_path=False, blocking=blocking)
        )
        try:
            held.enter_context(
                safe_state.hold_state_file(
                    home, personal.PERSONAL, "projects.lock", blocking=blocking
                )
            )
        except safe_state.StateFileUnsafeError as exc:
            raise PersonalError(f"Cannot lock your projects in {_SHOWN}.") from exc
        yield


def _change(edit: Callable[[Groups], Iterable[Group]]) -> Groups:
    with _lock():
        return _replace(load(), edit)


def _replace(before: Groups, edit: Callable[[Groups], Iterable[Group]]) -> Groups:
    """Called under the lock."""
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


def _split(name: str) -> tuple[str, str]:
    found = _MARKED.fullmatch(name)
    return (found[1], found[2]) if found else (name, "")


def key(name: str) -> str:
    """What stays the same when a project gets another name or other repositories."""
    name, _ = _split(name)
    if name.casefold() in _LOOSE:
        return UNGROUPED
    return find(name).id


def reference(name: str) -> str:
    """Its ID, with the mark of its repositories if the name came with one."""
    _, expected = _split(name)
    return f"{key(name)}.{expected}" if expected else key(name)


def find(name: str) -> Group:
    return _match(load(), _split(name)[0])


def mark(projects: Iterable[Registration]) -> str:
    """Which repositories these are. An alias can stand for another one tomorrow."""
    rows = sorted(f"{p.alias}\0{p.common_dir}" for p in projects)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:8]


def is_repository_reference(value: str) -> bool:
    alias, _, reference = value.partition("@")
    return bool(
        alias
        and "/" not in alias
        and (_REPOSITORY_MARK.fullmatch(reference) or _MARKED.fullmatch(reference))
    )


def command_repository(scope: Scope | str | None, alias: str) -> str:
    """Keep the repository selection a person used when copying a suggested command."""
    if isinstance(scope, str):
        return scope if is_repository_reference(scope) else alias
    if scope and scope.repo and is_repository_reference(scope.repo):
        return scope.repo
    if scope and scope.project and _MARKED.fullmatch(scope.project):
        return f"{alias}@{scope.project}"
    return alias


def bound_repository(project: Registration) -> Scope:
    return Scope(repo=f"{project.alias}@repo.{mark([project])}")


def bound(name: str) -> str:
    """The project with the repositories that it has now. Once they differ, this stops working.

    Pages and conversations keep what they read, and that must not mix with a changed project.
    """
    return f"{key(name)}.{mark(covered(Scope(project=name)))}"


def _new(name: str) -> str:
    """A name can never stand for exact repositories. Earlier versions allowed a few of these."""
    if _MARKED.fullmatch(" ".join(name.split()).casefold()):
        raise PersonalError("Use a name that does not look like the ID of a project.")
    return name


def create(name: str, repos: Iterable[Registration] = (), color: Color | None = None) -> Group:
    identifier = secrets.token_hex(6)
    _new(name)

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


@contextmanager
def joining(
    approved: Group, folders: Iterable[Path], *, verify: Callable[[], None] | None = None
) -> Iterator[None]:
    """Repositories that the caller registers inside, under the lock of the registry.

    Until then no view shows them, so they never appear without their project. Nobody can change
    the project before that either. If registering them fails, the project is as it was.
    """
    new = tuple(folders)

    def same(group: Group) -> bool:
        # An earlier attempt that stopped halfway could have left some of these behind.
        rows = (tuple(p for p in g.repositories if p not in new) for g in (group, approved))
        return (group.id, group.name) == (approved.id, approved.name) and len(set(rows)) == 1

    with _lock():
        before = load()
        if not any(same(g) for g in before.projects):
            raise PersonalError(f"{approved.name} changed meanwhile. Nothing was registered.")
        try:
            _replace(
                before,
                lambda state: (
                    g.model_copy(update={"repositories": (*g.repositories, *new)})
                    if g.id == approved.id
                    else g
                    for g in state.projects
                ),
            )
            if verify:
                verify()
            yield
        except BaseException:
            # The registry can be visible even when syncing its directory failed.
            # Preserve membership when publication is visible or cannot be checked.
            try:
                registered = {project.common_dir for project in personal.registry().projects}
            except PersonalError:
                registered = set(new)
            if registered.isdisjoint(new):
                _replace(load(), lambda _: before.projects)
            raise


def remove(name: str, repos: Iterable[Registration]) -> Group:
    """Out of this project only. The repositories stay registered."""

    def edit(group: Group) -> dict[str, object]:
        gone = set(_registered(repos))
        return {"repositories": tuple(p for p in group.repositories if p not in gone)}

    return _update(name, edit)


def save(
    key: str | None,
    *,
    name: str | None,
    color: Color | None,
    added: Iterable[Registration],
    removed: Iterable[Registration],
) -> Group:
    """One form on the page. It applies as a whole, or not at all. None keeps what is there."""
    if key is None:
        return create(name or "", added, color)
    if name is not None:
        _new(name)
    add, remove = tuple(added), tuple(removed)

    def edit(group: Group) -> dict[str, object]:
        current = _registered((*add, *remove))
        gone = set(current[len(add) :])
        kept = (p for p in group.repositories if p not in gone)
        return {
            "name": group.name if name is None else name,
            "color": color or group.color,
            "repositories": (*kept, *current[: len(add)]),
        }

    return _update(key, edit)


def rename(name: str, new: str) -> Group:
    return _update(name, lambda _: {"name": _new(new)})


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


def _snapshot(*, blocking: bool = True) -> tuple[Registry, Groups]:
    """Both files as they were at one moment.

    A repository clears its projects under this lock, after it leaves and before it comes back.
    So no membership here is older than its registration.
    """
    with _lock(blocking=blocking):
        return personal.registry(), load()


def listed() -> GroupList:
    registry, state = _snapshot()
    projects = registry.projects
    rest = _ungrouped(projects, state)
    return GroupList(
        projects=tuple(
            GroupView(
                id=g.id,
                name=g.name,
                color=g.color,
                repositories=tuple(p.alias for p in found),
                mark=mark(found),
            )
            for g in state.projects
            for found in [members(g, projects)]
        ),
        ungrouped=tuple(p.alias for p in rest),
        ungrouped_mark=mark(rest),
        registered=mark(projects),
    )


def _ungrouped(projects: tuple[Registration, ...], state: Groups) -> tuple[Registration, ...]:
    grouped = {path for g in state.projects for path in g.repositories}
    return tuple(p for p in projects if p.common_dir not in grouped)


def select(
    scope: Scope | str | None, *, blocking: bool = True
) -> tuple[Registry, tuple[Registration, ...]]:
    """The registry and the repositories of one view in it. A string is one alias.

    Nothing unknown or empty ever widens to all of them.
    """
    if isinstance(scope, str):
        scope = Scope(repo=scope)
    if scope and scope.repo and "@" in scope.repo:
        alias, _, reference = scope.repo.partition("@")
        if target := _REPOSITORY_MARK.fullmatch(reference):
            registry = personal.registry()
            project = personal.by_alias(alias, registry)
            if target[1] != mark([project]):
                raise PersonalError(
                    f"{alias!r} is another repository now. Start a new conversation."
                )
            return registry, (project,)
        if not _MARKED.fullmatch(reference):
            raise PersonalError("Use the complete repository and project reference.")
        registry, selected = select(Scope(project=reference), blocking=blocking)
        for member in selected:
            if member.alias == alias:
                return registry, (member,)
        raise PersonalError(f"{alias!r} is outside this project.")
    if scope is None or scope.project is None:
        # A damaged list of projects stops only what needs it.
        registry = personal.registry()
        if scope is None or scope.repo is None:
            return registry, registry.projects
        return registry, (personal.selection(scope.repo, registry),)
    registry, groups = _snapshot(blocking=blocking)
    name, expected = _split(scope.project)
    loose = name.casefold() in _LOOSE
    projects = registry.projects
    found = _ungrouped(projects, groups) if loose else members(_match(groups, name), projects)
    if expected and expected != mark(found):
        raise PersonalError(
            "The repositories of this project have changed. "
            "Refresh the page, or start a new conversation."
        )
    return registry, found


def covered(scope: Scope | str | None) -> tuple[Registration, ...]:
    return select(scope)[1]

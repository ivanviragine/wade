"""Local registry and privacy rules shared by hooks, checkpoints and daily views."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from pathspec import GitIgnoreSpec
from pydantic import ValidationError

from wade.models.activity import Exclusions, Location, Registration, Registry
from wade.models.config import Tracker
from wade.models.continuity import Checkout, Snapshot
from wade.models.run import Run
from wade.services import associations
from wade.utils import safe_state
from wade.utils.filelock import file_lock

PERSONAL = ("personal",)
REGISTRY = "repositories.json"
ASK_REGISTRY_ENV = "WADE_ASK_REGISTRY"
_SETTINGS_BYTES = 4 * 1024 * 1024


class PersonalError(ValueError):
    """An actionable local workflow error."""


def legacy_registry_lock(*, blocking: bool = True) -> AbstractContextManager[None]:
    path = Path.home() / ".wade" / Path(*PERSONAL) / REGISTRY
    return file_lock(path, create_parent=False, blocking=blocking)


@contextmanager
def registry_lock(*, blocking: bool = True) -> Iterator[None]:
    with (
        legacy_registry_lock(blocking=blocking),
        safe_state.hold_state_file(Path.home(), PERSONAL, "repositories.lock", blocking=blocking),
    ):
        yield


def registry() -> Registry:
    try:
        data = safe_state.read_state_file_strict(Path.home(), PERSONAL, REGISTRY)
        state = Registry.model_validate_json(data)
    except safe_state.StateFileError as exc:
        if not isinstance(exc.__cause__, FileNotFoundError):
            raise PersonalError("Cannot read the personal repository registry.") from exc
        state = Registry()
    except ValidationError:
        raise PersonalError(
            "Invalid personal repository registry. The file was preserved."
        ) from None
    if (expected := os.environ.get(ASK_REGISTRY_ENV)) is not None:
        from wade.services import repo_groups

        if expected != repo_groups.mark(state.projects):
            raise PersonalError("Your repositories changed. Start a new conversation.")
    return state


def save_registry(value: Registry) -> None:
    if not safe_state.atomic_write_state_file(
        Path.home(), PERSONAL, REGISTRY, value.model_dump_json().encode()
    ):
        raise PersonalError("Cannot save the personal registry. Check ~/.wade/personal.")


def registration(common: Path, state: Registry | None = None) -> Registration | None:
    return next((p for p in (state or registry()).projects if p.common_dir == common), None)


def by_alias(alias: str, state: Registry | None = None) -> Registration:
    for project in (state or registry()).projects:
        if project.alias == alias:
            return project
    raise PersonalError(f"Unknown repository {alias!r}. Run wade repo list.")


def selection(alias: str, state: Registry | None = None) -> Registration:
    from wade.git.checkout import checkout_locations

    if "@" in alias:
        from wade.services import repo_groups

        return repo_groups.covered(alias)[0]
    if alias != ".":
        return by_alias(alias, state)
    _, common = checkout_locations(Path.cwd())
    here = registration(common, state)
    if not here:
        raise PersonalError("Register this checkout first with wade repo add .")
    return here


def _settings(root: Path) -> bytes | None:
    """Read one regular checkout settings file without waiting for a pipe."""
    path = root / ".wade.yml"
    if not root.is_dir() or path.is_symlink():
        raise PersonalError(f"{root} · cannot verify project settings.")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError:
        raise PersonalError(f"{root} · cannot verify project settings.") from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise PersonalError(f"{root} · project settings must be a regular file.")
        if info.st_size <= _SETTINGS_BYTES:
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                contents = stream.read(_SETTINGS_BYTES + 1)
            if len(contents) <= _SETTINGS_BYTES:
                return contents
        raise PersonalError(f"{root} · project settings exceed 4 MiB.")
    except OSError:
        raise PersonalError(f"{root} · cannot verify project settings.") from None
    finally:
        os.close(descriptor)


def tracker(project: Registration, *, end: float | None = None) -> Tracker | None:
    """A personal connection is scoped to this registration, never to delivery."""
    from wade.git.checkout import origin_repository

    if project.provider:
        return project.provider
    return _tracker(
        project, _settings(project.root), lambda: origin_repository(project.root, end=end)
    )


def _tracker(
    project: Registration, contents: bytes | None, origin: Callable[[], str | None]
) -> Tracker | None:
    from wade.config.loader import ConfigError, is_delivery_data
    from wade.config.recipes import parse_settings
    from wade.git.checkout import is_github_repository

    if project.provider:
        return project.provider
    if contents is not None and is_delivery_data(contents):
        try:
            return parse_settings(contents).provider
        except ConfigError:
            raise PersonalError("Check the provider and project settings in .wade.yml.") from None
    return Tracker() if is_github_repository(origin()) else None


def settings_stamp(project: Registration) -> tuple[tuple[int, ...] | None, ...]:
    """Check the checkout binding and notice changes to its local settings across a read."""
    from wade.git.activity import locate
    from wade.git.checkout import file_stamp, origin_config_stamp

    current = locate(project.root, (project,))
    if not current or (current.path, current.common_dir) != (project.root, project.common_dir):
        raise PersonalError("Repository checkout changed. Read it again first.")
    return file_stamp(project.root / ".wade.yml"), *origin_config_stamp(project.common_dir)


def effective_settings(
    project: Registration, origin: str | None, *, keep_pr_evidence: bool = False
) -> tuple[Tracker | None, Exclusions]:
    """Read tracker and exclusion settings from one checkout snapshot."""
    contents = _settings(project.root)
    try:
        tracker = _tracker(project, contents, lambda: origin)
    except PersonalError:
        if not keep_pr_evidence:
            raise
        tracker = None
    return tracker, _exclusions(project.root, contents, project.exclude)


def exclusions(project: Registration) -> Exclusions:
    """Personal filters always apply, including while working on a different branch."""
    return project_exclusions(project.root, project.exclude)


def project_exclusions(root: Path, local: Exclusions | None = None) -> Exclusions:
    return _exclusions(root, _settings(root), local or Exclusions())


def _exclusions(root: Path, contents: bytes | None, local: Exclusions) -> Exclusions:
    if contents is None:
        return local
    import yaml

    from wade.config.loader import ConfigError
    from wade.config.recipes import _ProjectLoader

    try:
        raw = yaml.load(contents.decode("utf-8"), Loader=_ProjectLoader)
        if not isinstance(raw, dict):
            raise PersonalError("Expected a project settings file.")
        if raw.get("exclude") is None:
            return local
        rules = Exclusions.model_validate(raw["exclude"])
    except (OSError, ValueError, RecursionError, ConfigError, yaml.YAMLError):
        raise PersonalError(f"{root} · cannot verify exclusions in .wade.yml.") from None
    return combine(local, rules)


def delivery_rules(common: Path, rules: Exclusions | None) -> Exclusions:
    """Use the selected base and local registration for delivery exclusions."""
    project = registration(common)
    return combine(project.exclude if project else Exclusions(), rules or Exclusions())


def combine(local: Exclusions, rules: Exclusions) -> Exclusions:
    return Exclusions(
        paths=local.paths + rules.paths,
        branches=local.branches + rules.branches,
        tasks=local.tasks + rules.tasks,
        lists=local.lists + rules.lists,
    )


def observes(
    location: Location | Checkout, rules: Exclusions, *, delivery: Run | None = None
) -> bool:
    if any(fnmatchcase(location.branch or "", glob) for glob in rules.branches):
        return False
    if rules.tasks or rules.lists:
        try:
            link = associations.read(location)
            if location.branch:
                from wade.services.delivery import records

                # Daily refresh has already selected the latest delivery for this checkout.
                runs = (delivery,) if delivery else records.history(location.common_dir)
                for run in runs:
                    if (run.checkout, run.branch) != (location.path, location.branch):
                        continue
                    if not associations.permitted(run.preview, rules) or associations.withheld(
                        run.common, run.preview.key
                    ):
                        return False
                    break
        except ValueError:
            return False
        if link and link.task and not associations.permitted(link.task, rules):
            return False
    return True


def visible_worktree(project: Registration, observed: Location) -> bool:
    """Check the live worktree before exposing its files or opening its directory."""
    from wade.git.activity import locate

    current = locate(observed.path, (project,))
    return bool(
        current
        and current.path == observed.path
        and current.common_dir == observed.common_dir == project.common_dir
        and current.branch == observed.branch
        and (current.branch is not None or current.head == observed.head)
        and observes(current, exclusions(project))
    )


@lru_cache(maxsize=64)
def _paths(patterns: tuple[str, ...]) -> GitIgnoreSpec:
    # Patterns are exclusions only. A project must never negate a local rule.
    return GitIgnoreSpec.from_lines("\\#" + p[1:] if p.startswith("#") else p for p in patterns)


def included(path: str, rules: Exclusions) -> bool:
    """Match Git-style globs including zero directories for **/."""
    if not path or path.startswith("/") or {"..", ".git", ".wade"} & set(path.split("/")):
        return False
    return not _paths(rules.paths).match_file(path)


_PIECES = re.compile(r"\*\*/|\*+|\?|\[[!^]?\]?(?:\[:\w+:\]|[^\]])*\]|\\.|/|[^*?/]")
_BREAK = re.compile(r"\\[nrt]|\x1b\[[0-9;]*m")
_BYTES = re.compile(r"(?:\\[0-3][0-7]{2})+")  # How Git writes letters outside ASCII.


@lru_cache(maxsize=64)
def _mentions(patterns: tuple[str, ...]) -> re.Pattern[str]:
    """The same globs inside other text.

    A file name can hold spaces and quotes, so nothing says where one starts or ends.
    When in doubt, this finds too much.
    """
    found = []
    for pattern in patterns:
        name = pattern.rstrip().rstrip("\\")
        below = name.endswith(("/", "/*", "/**"))  # Only what is in the folder.
        while name.startswith("**/"):
            name = name[3:]
        start = "" if name.startswith("*") else r"(?<![\w-])"
        body = ""
        for piece in _PIECES.findall((name.rstrip("*") if below else name).lstrip("*")):
            if piece == "**/":
                body += r"(?:[^\n]*[/\\])?"
            elif piece == "/":
                body += r"[/\\]+"
            elif piece[0] == "*":
                body += r"[^/\\\n]*"
            elif piece == "?" or len(piece) > 2:  # One character, whatever a class allows.
                body += r"[^/\\\n]"
            else:
                body += re.escape(piece[-1])
        found.append(start + body + ("" if below else r"(?![\w-]|\.\w)"))
    return re.compile("|".join(found))


def names_excluded(text: str, rules: Exclusions) -> bool:
    """Whether some output mentions an excluded file, also below a folder of another computer."""
    if not rules.paths:
        return False
    plain = _BYTES.sub(
        lambda m: bytes(int(b, 8) for b in m[0].split("\\")[1:]).decode(errors="replace"), text
    )
    # A log can hold a name as a program, a URL, a shell or another log writes it.
    spellings = (text, unquote(text), re.sub(r"\\(\W)", r"\1", plain), _BREAK.sub(" ", text))
    return any(_mentions(rules.paths).search(spelling) for spelling in spellings)


def visible_file(root: Path, path: Path, rules: Exclusions) -> bool:
    """A file outside the checkout has no path that a filter could name."""
    return not path.is_relative_to(root) or included(path.relative_to(root).as_posix(), rules)


def visible_snapshot(snapshot: Snapshot, rules: Exclusions) -> Snapshot:
    changes = tuple(
        change
        for change in snapshot.changes
        if included(change.path, rules)
        and (change.original_path is None or included(change.original_path, rules))
    )
    return snapshot.model_copy(update={"changes": changes})

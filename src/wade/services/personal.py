"""Local registry and privacy rules shared by hooks, checkpoints and daily views."""

from __future__ import annotations

from fnmatch import fnmatchcase
from pathlib import Path

from pydantic import ValidationError

from wade.models.activity import Exclusions, Location, Registration, Registry
from wade.models.continuity import Checkout, Snapshot
from wade.utils import safe_state

PERSONAL = ("personal",)
REGISTRY = "repositories.json"


class PersonalError(ValueError):
    """An actionable local workflow error."""


def registry() -> Registry:
    try:
        data = safe_state.read_state_file_strict(Path.home(), PERSONAL, REGISTRY)
        return Registry.model_validate_json(data)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return Registry()
        raise PersonalError("Cannot read the personal repository registry.") from exc
    except ValidationError:
        raise PersonalError(
            "Invalid personal repository registry. The file was preserved."
        ) from None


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


def exclusions(project: Registration) -> Exclusions:
    """Personal filters always apply, including while working on a different branch."""
    path = project.root / ".wade.yml"
    if not project.root.is_dir() or path.is_symlink():
        raise PersonalError(f"{project.alias} · cannot verify project exclusions.")
    if not path.exists():
        return project.exclude
    import yaml

    from wade.config.loader import ConfigError
    from wade.config.recipes import _ProjectLoader

    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_ProjectLoader)
        if not isinstance(raw, dict):
            raise PersonalError("Expected a project settings file.")
        rules = Exclusions.model_validate(raw.get("exclude", {}))
    except (OSError, ValueError, RecursionError, ConfigError, yaml.YAMLError):
        raise PersonalError(f"{project.alias} · cannot verify exclusions in .wade.yml.") from None
    local = project.exclude
    return Exclusions(
        paths=local.paths + rules.paths,
        branches=local.branches + rules.branches,
        tasks=local.tasks + rules.tasks,
        lists=local.lists + rules.lists,
    )


def observes(location: Location | Checkout, rules: Exclusions) -> bool:
    return not any(fnmatchcase(location.branch or "", glob) for glob in rules.branches)


def included(path: str, rules: Exclusions) -> bool:
    """Match checkout-relative paths and directory prefixes, including deleted files."""
    if not path or path.startswith("/") or {"..", ".git", ".wade"} & set(path.split("/")):
        return False
    return not any(
        path == pattern.rstrip("/")
        or path.startswith(pattern.rstrip("/") + "/")
        or fnmatchcase(path, pattern)
        for pattern in rules.paths
    )


def visible_snapshot(snapshot: Snapshot, rules: Exclusions) -> Snapshot:
    changes = tuple(
        change
        for change in snapshot.changes
        if included(change.path, rules)
        and (change.original_path is None or included(change.original_path, rules))
    )
    return snapshot.model_copy(update={"changes": changes})

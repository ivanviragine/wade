"""Local registry and privacy rules shared by hooks, checkpoints and daily views."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

from pathspec import GitIgnoreSpec
from pydantic import ValidationError

from wade.models.activity import Exclusions, Location, Registration, Registry
from wade.models.config import Tracker
from wade.models.continuity import Checkout, Snapshot
from wade.models.run import Run
from wade.services import associations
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


def tracker(project: Registration) -> Tracker | None:
    """A personal connection is scoped to this registration, never to delivery."""
    from wade.config.loader import ConfigError, is_delivery_file
    from wade.config.recipes import parse_settings
    from wade.git.checkout import origin_repository

    if project.provider:
        return project.provider
    path = project.root / ".wade.yml"
    if path.is_symlink():
        raise PersonalError("Cannot read project settings through a symlink.")
    if path.is_file() and is_delivery_file(path):
        try:
            return parse_settings(path.read_bytes()).provider
        except ConfigError:
            raise PersonalError("Check the provider and project settings in .wade.yml.") from None
    origin = origin_repository(project.root)
    return Tracker() if origin and origin.startswith("github.com/") else None


def exclusions(project: Registration) -> Exclusions:
    """Personal filters always apply, including while working on a different branch."""
    return project_exclusions(project.root, project.exclude)


def project_exclusions(root: Path, local: Exclusions | None = None) -> Exclusions:
    local = local or Exclusions()
    path = root / ".wade.yml"
    if not root.is_dir() or path.is_symlink():
        raise PersonalError(f"{root} · cannot verify project exclusions.")
    if not path.exists():
        return local
    import yaml

    from wade.config.loader import ConfigError
    from wade.config.recipes import _ProjectLoader

    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_ProjectLoader)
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


@lru_cache(maxsize=64)
def _paths(patterns: tuple[str, ...]) -> GitIgnoreSpec:
    # Patterns are exclusions only. A project must never negate a local rule.
    return GitIgnoreSpec.from_lines("\\#" + p[1:] if p.startswith("#") else p for p in patterns)


def included(path: str, rules: Exclusions) -> bool:
    """Match Git-style globs including zero directories for **/."""
    if not path or path.startswith("/") or {"..", ".git", ".wade"} & set(path.split("/")):
        return False
    return not _paths(rules.paths).match_file(path)


def names_excluded(text: str, rules: Exclusions) -> bool:
    """Whether some output mentions an excluded file, also below a folder of another computer."""
    if not rules.paths:
        return False
    spec = _paths(rules.paths)
    for word in set(re.findall(r"[\w@.+/\\-]+", text)):
        parts = [part for part in word.replace("\\", "/").split("/") if part not in ("", ".")]
        if any(spec.match_file("/".join(parts[i:])) for i in range(len(parts))):
            return True
    return False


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

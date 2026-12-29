"""Personal defaults for one computer and private overrides in its primary checkout."""

from __future__ import annotations

import difflib
import hashlib
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

import yaml
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.recipes import _ProjectLoader
from wade.git.checkout import (
    checkout_locations,
    exclude_private_file,
    ignored_private_file,
    primary_checkout,
)
from wade.models.ask import AskChoice
from wade.models.defaults import Defaults, Layers, Scope
from wade.models.recipe import DeliveryConfig, ModelChoice, Tools
from wade.models.task import Complexity
from wade.services import approval, jobs
from wade.utils import safe_state
from wade.utils.filelock import file_lock

GLOBAL = "config.yml"
LOCAL = ".wade.local.yml"
_CHANGED = "Personal settings changed. Refresh and review the new values."


def _global() -> bytes | None:
    try:
        return safe_state.read_state_file_strict(Path.home(), (), GLOBAL)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise ConfigError("Cannot read ~/.wade/config.yml. Check its permissions.") from None


def _local(root: Path) -> bytes | None:
    path = root / LOCAL
    if not os.path.lexists(path):
        return None
    error = f"Use a regular, untracked and Git-ignored {LOCAL} in the primary checkout."
    if path.is_symlink() or not path.is_file() or not ignored_private_file(root, LOCAL):
        raise ConfigError(error)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        entry = os.fstat(fd)
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            raise ConfigError(error)
        data = stream.read(safe_state.MAX_STATE_FILE_BYTES + 1)
        if len(data) > safe_state.MAX_STATE_FILE_BYTES:
            raise ConfigError("Personal settings are too large.")
        return data


def validate(values: Defaults, scope: Scope) -> None:
    if scope == "local" and (values.recipes or values.reviewers):
        raise ConfigError(
            "Only global defaults can suggest recipes and reviewers for new repositories."
        )
    if values.assistant:
        from crossby.ai_tools import AbstractAITool

        from wade.services.delivery.runtime import check_choice

        check_choice(values.assistant, AbstractAITool.get(values.assistant.tool))


def _parse(raw: bytes | None, scope: Scope) -> Defaults:
    if raw is None:
        return Defaults()
    try:
        data = yaml.load(raw.decode("utf-8"), Loader=_ProjectLoader)
        values = Defaults.model_validate(data if data is not None else {})
    except (ValidationError, yaml.YAMLError, UnicodeError, RecursionError, ConfigError):
        name = LOCAL if scope == "local" else "~/.wade/config.yml"
        raise ConfigError(
            f"Check {name}. Use assistant, timeouts and global starter preferences only."
        ) from None
    validate(values, scope)
    return values


def read(root: Path | None = None) -> Layers:
    shared = _global()
    local = _local(root) if root is not None else None
    everywhere, checkout = _parse(shared, "global"), _parse(local, "local")
    mark = hashlib.sha256(repr((root, shared, local)).encode()).hexdigest()
    return Layers(
        everywhere=everywhere,
        checkout=checkout,
        revision=mark,
        effective=checkout.assistant or everywhere.assistant,
        source="local" if checkout.assistant else "global" if everywhere.assistant else "detected",
    )


def resolve(config: DeliveryConfig, layers: Layers) -> DeliveryConfig:
    """Resolve the delivery assistant only. The base still owns every policy and named role."""
    choice = layers.checkout.assistant
    if not choice and not config.ai.default_tool:
        choice = layers.everywhere.assistant
    if not choice:
        return config
    models = dict(config.models)
    if choice.model or choice.effort:
        tiers = dict(models.get(choice.tool, {}))
        for tier in Complexity:
            if layers.checkout.assistant or tier not in tiers:
                tiers[tier] = ModelChoice(model=choice.model, effort=choice.effort)
        models[choice.tool] = tiers
    return config.model_copy(update={"ai": Tools(default_tool=choice.tool), "models": models})


def describe(root: Path, config: DeliveryConfig) -> Layers:
    layers = read(root)
    active = resolve(config, layers)
    tool = active.ai.default_tool
    if not tool:
        return layers
    tier = active.models.get(tool, {}).get(Complexity.MEDIUM, ModelChoice())
    try:
        choice = AskChoice(tool=tool, model=tier.model, effort=tier.effort)
    except ValidationError:
        # A shared draft may still need repairs. Never turn its values into chat arguments.
        choice = AskChoice(tool=tool)
    source = (
        "repository" if config.ai.default_tool and not layers.checkout.assistant else layers.source
    )
    return layers.model_copy(update={"source": source, "effective": choice})


def _encode(values: Defaults) -> bytes:
    data = values.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode()


def _save_local(root: Path, before: bytes | None, after: bytes) -> None:
    path = root / LOCAL
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as temporary:
        tmp = Path(temporary.name)
        try:
            temporary.write(after)
            temporary.flush()
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
    try:
        if before is None:
            path.hardlink_to(tmp)
        else:
            if _local(root) != before:
                raise ConfigError(_CHANGED)
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save(
    root: Path | None, scope: Scope, values: Defaults, revision: str, show: Callable[[str], None]
) -> bool:
    """CLI or browser job only. Bind consent to the destination, both layers and exact diff."""
    if root is None and scope == "local":
        raise ConfigError("Open a primary checkout to edit local overrides.")
    validate(values, scope)
    if read(root).revision != revision:
        raise ConfigError(_CHANGED)
    local = scope == "local" and root is not None
    common = checkout_locations(root)[1] if root else None
    if root and primary_checkout(root) != root:
        raise ConfigError(_CHANGED)
    if local and root:
        path = root / LOCAL
        before = _local(root)
        ignore = not ignored_private_file(root, LOCAL)
    else:
        path = Path.home() / ".wade" / GLOBAL
        before = _global()
        ignore = False
    after = _encode(values)
    if len(after) > safe_state.MAX_STATE_FILE_BYTES:
        raise ConfigError("Personal settings are too large.")
    if read(root).revision != revision:
        raise ConfigError(_CHANGED)
    if before == after:
        raise ConfigError("No personal settings changed.")
    diff = "\n".join(
        difflib.unified_diff(
            (before or b"").decode().splitlines(),
            after.decode().splitlines(),
            fromfile=str(path) if before is not None else "/dev/null",
            tofile=str(path),
            lineterm="",
        )
    )
    if ignore:
        diff = f"Also add /{LOCAL} to this clone's Git info/exclude to keep it private.\n\n" + diff
    show(diff)
    if not approval.confirm_action(f"Save personal defaults to {path}?", "wade ui"):
        return False
    with (
        file_lock(Path.home() / ".wade" / GLOBAL, create_parent=False, resolve_path=False),
        jobs.uninterrupted(),
    ):
        if read(root).revision != revision or (
            root and (checkout_locations(root) != (root, common) or primary_checkout(root) != root)
        ):
            raise ConfigError(_CHANGED)
        if local and root and common:
            if ignore != (not ignored_private_file(root, LOCAL)):
                raise ConfigError(_CHANGED)
            if ignore:
                exclude_private_file(common, LOCAL)
                if not ignored_private_file(root, LOCAL):
                    raise ConfigError(
                        "Added the Git exclude entry. Check competing ignore rules before saving."
                    )
            _save_local(root, before, after)
        elif not safe_state.atomic_write_state_file(Path.home(), (), GLOBAL, after):
            raise ConfigError("Cannot save ~/.wade/config.yml.")
    return True

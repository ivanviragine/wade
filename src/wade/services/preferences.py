"""One local project settings preview for the CLI, personal skill and cockpit."""

from __future__ import annotations

import difflib
import hashlib
import json
from collections.abc import Callable
from io import StringIO
from pathlib import Path

import yaml
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from pydantic import JsonValue
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from wade.config.loader import CONFIG_FILENAME, ConfigError
from wade.config.recipes import parse_settings
from wade.git.checkout import checkout_locations, primary_checkout
from wade.git.delivery import local_default, origin_fingerprint
from wade.models.preferences import (
    Comparison,
    Configuration,
    Directory,
    DirectoryQuery,
    Edit,
    Proposal,
    ToolDefaults,
)
from wade.models.recipe import Setup
from wade.providers import clickup_directory
from wade.services import project_setup
from wade.utils import safe_state

_FOLDER = ("setup",)
_PREVIEW = "preview.json"
_STALE = "Settings, checkout or proposal changed. Preview your changes again."


def discover(query: DirectoryQuery, *, token_env: str = "CLICKUP_API_TOKEN") -> Directory:
    return clickup_directory.discover(query, token_env=token_env)


def _current(path: Path) -> tuple[Path, Path, bytes | None, str, str]:
    root, common = checkout_locations(path)
    if primary_checkout(root) != root:
        raise ConfigError(f"Configure the primary checkout at {primary_checkout(root)}.")
    content = project_setup.local_content(root)
    if content is not None:
        parse_settings(content)
    origin = origin_fingerprint(root)
    source = json.dumps([str(root), origin, content.decode() if content is not None else None])
    return root, common, content, origin, hashlib.sha256(source.encode()).hexdigest()


def _initial(root: Path, tool: AIToolID | None) -> bytes:
    # Reuse init's detection, checks and recipe mapping even on a host without a writer.
    setup = project_setup.propose(root, ai=tool or AIToolID.CODEX)
    if setup.existing:
        raise ConfigError(_STALE)
    if tool:
        return setup.content
    settings = yaml.safe_load(setup.content)
    del settings["ai"], settings["models"]
    return yaml.safe_dump(settings, sort_keys=False).encode()


def inspect(path: Path) -> Configuration:
    root, _, content, _, revision = _current(path)
    installed = AbstractAITool.detect_installed()
    source = content or _initial(root, project_setup.recommended_tool(installed))
    return Configuration(
        root=root,
        revision=revision,
        existing=content is not None,
        default_branch=local_default(root),
        settings=yaml.safe_load(source),
        tools=tuple(
            ToolDefaults(
                tool=tool, installed=tool in installed, models=project_setup.model_defaults(tool)
            )
            for tool in AIToolID
        ),
    )


def _merge(data: dict[str, JsonValue], patch: dict[str, JsonValue]) -> None:
    for key, value in patch.items():
        if value is None:
            data.pop(key, None)
        elif isinstance(value, dict):
            old = data.get(key)
            if not isinstance(old, dict):
                old = {}
                data[key] = old
            _merge(old, value)
        else:
            data[key] = value


def _render(source: bytes, patch: dict[str, JsonValue]) -> bytes:
    # Check the intended change independently of YAML comments, aliases and formatting.
    expected = yaml.safe_load(source)
    _merge(expected, patch)
    config = parse_settings(json.dumps(expected).encode())
    if expected == yaml.safe_load(source):
        return source
    editor = YAML(typ="rt")
    editor.preserve_quotes = True
    editor.version = (1, 1)
    editor.width = 100
    try:
        tree = editor.load(source.decode())
        _merge(tree, patch)
        stream = StringIO()
        editor.dump(tree, stream)
        result = stream.getvalue().removeprefix("%YAML 1.1\n---\n").encode()
    except (YAMLError, TypeError, ValueError):
        raise ConfigError("Cannot preserve this YAML. Edit .wade.yml directly.") from None
    if parse_settings(result) != config:
        raise ConfigError("Editing this YAML would change other settings. Edit .wade.yml directly.")
    return result


def _id(proposal: Proposal) -> str:
    return hashlib.sha256(proposal.model_dump_json().encode()).hexdigest()[:20]


def propose(path: Path, edit: Edit) -> Comparison:
    """Store only the latest preview in this clone. No command runs or files are approved."""
    root, common, current, _, revision = _current(path)
    if edit.revision is not None and edit.revision != revision:
        raise ConfigError(_STALE)
    if current is None:
        ai = edit.patch.get("ai")
        name = ai.get("default_tool") if isinstance(ai, dict) else None
        tool = (
            AIToolID(name)
            if isinstance(name, str)
            else project_setup.recommended_tool(AbstractAITool.detect_installed())
        )
        source = _initial(root, tool)
    else:
        source = current
    result = _render(source, edit.patch)
    if current == result:
        raise ConfigError("No settings changed.")
    proposal = Proposal(revision=revision, content=result.decode())
    raw = proposal.model_dump_json().encode()
    if len(raw) > safe_state.MAX_STATE_FILE_BYTES or not safe_state.atomic_write_state_file(
        common, _FOLDER, _PREVIEW, raw
    ):
        raise ConfigError("Cannot store this settings preview. Check the size and Git directory.")
    key = _id(proposal)
    diff = "\n".join(
        difflib.unified_diff(
            (current or b"").decode().splitlines(),
            proposal.content.splitlines(),
            fromfile=CONFIG_FILENAME if current else "/dev/null",
            tofile=CONFIG_FILENAME,
            lineterm="",
        )
    )
    return Comparison(id=key, diff=diff, command=f"wade config apply {key}")


def apply(path: Path, key: str, show: Callable[[str], None]) -> bool:
    """Only a foreground operator can accept the complete reviewed file."""
    root, common, current, origin, revision = _current(path)
    raw = safe_state.read_state_file(common, _FOLDER, _PREVIEW)
    if not raw:
        raise ConfigError(_STALE)
    try:
        proposal = Proposal.model_validate_json(raw)
    except ValueError:
        raise ConfigError(_STALE) from None
    if _id(proposal) != key or proposal.revision != revision:
        raise ConfigError(_STALE)
    content = proposal.content.encode()
    parse_settings(content)
    setup = Setup(
        root=root,
        existing=current is not None,
        content=content,
        origin=origin,
        default_branch=local_default(root),
        hints=(),
    )
    show(f"Local settings · {root / CONFIG_FILENAME}\n{proposal.content}")
    return project_setup.save_setup(
        setup, draft_only=False, replace=current, continuation=f"wade config apply {key}"
    )

"""One local project settings preview for the CLI, personal skill and cockpit."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shlex
import sys
from collections.abc import Callable
from io import StringIO
from pathlib import Path

import yaml
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from pydantic import JsonValue, SecretStr
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from wade.config.loader import CONFIG_FILENAME, ConfigError
from wade.config.recipes import parse_settings, validate_review_requirements
from wade.config.status import validate_mapping
from wade.git.checkout import checkout_locations, primary_checkout, tracked_file
from wade.git.delivery import local_default, origin_fingerprint
from wade.git.repo import GitError
from wade.models.config import ProviderID
from wade.models.preferences import (
    Comparison,
    Configuration,
    Directory,
    DirectoryQuery,
    Edit,
    Proposal,
    ToolDefaults,
)
from wade.models.project import StatusBoard
from wade.models.recipe import DeliveryConfig, Setup
from wade.providers import clickup_directory
from wade.services import board_status, personal, project_setup, user_defaults
from wade.utils import safe_state

_FOLDER = ("setup",)
_PREVIEW = "preview.json"
# Associates a draft with a conversation. It conveys no permission to apply it.
SETUP_SESSION = "WADE_SETUP_SESSION"
_STALE = "Settings, checkout or proposal changed. Preview your changes again."


def discover(query: DirectoryQuery, *, path: Path, token: SecretStr | None = None) -> Directory:
    """Never use an environment key supplied by a browser, an agent or an unapproved file."""
    if token is not None:
        return clickup_directory.discover(query, token=token)
    token_env = "CLICKUP_API_TOKEN"
    try:
        root = primary_checkout(path)
    except GitError:
        pass
    else:
        _, common = checkout_locations(root)
        project = personal.registration(common)
        tracker = (project.provider if project else None) or project_setup.confirmed_tracker(
            root, common
        )
        if tracker and tracker.name == ProviderID.CLICKUP and tracker.api_token_env:
            token_env = tracker.api_token_env
    return clickup_directory.discover(query, token_env=token_env)


def board_options(path: Path, board: StatusBoard) -> Directory:
    return board_status.discover(primary_checkout(path), board)


def _current(path: Path) -> tuple[Path, Path, bytes | None, str, str]:
    root, common = checkout_locations(path)
    if primary_checkout(root) != root:
        raise ConfigError(f"Configure the primary checkout at {primary_checkout(root)}.")
    content = project_setup.local_content(root)
    if content is not None:
        parse_settings(content)
    origin = origin_fingerprint(root)
    source = json.dumps(
        [
            str(root),
            origin,
            content.decode() if content is not None else None,
            user_defaults.read(root).revision,
        ]
    )
    return root, common, content, origin, hashlib.sha256(source.encode()).hexdigest()


def missing_revision(path: Path) -> str | None:
    """Identify this checkout and origin only while the file is absent."""
    if os.path.lexists(path / CONFIG_FILENAME):
        return None
    root, _, current, _, revision = _current(path)
    if current is not None or tracked_file(root, CONFIG_FILENAME, branch=local_default(root)):
        return None
    return revision


def _initial(root: Path, tool: AIToolID | None) -> bytes:
    # Reuse init's detection, checks and recipe mapping even on a host without a writer.
    inherit = tool is None and user_defaults.read(root).effective is not None
    setup = project_setup.propose(root, ai=None if inherit else tool or AIToolID.CODEX)
    if setup.existing:
        raise ConfigError(_STALE)
    if tool or inherit:
        return setup.content
    settings = yaml.safe_load(setup.content)
    del settings["ai"], settings["models"]
    return yaml.safe_dump(settings, sort_keys=False).encode()


def _displayed(
    root: Path, content: bytes | None, revision: str, installed: list[AIToolID] | None = None
) -> tuple[bytes, str]:
    """A fresh draft depends on detected tools, documented checks and the task file."""
    if content is not None:
        return content, revision
    if installed is None:
        installed = AbstractAITool.detect_installed()
    source = _initial(
        root,
        None if user_defaults.read(root).effective else project_setup.recommended_tool(installed),
    )
    return source, hashlib.sha256(revision.encode() + source).hexdigest()


def inspect(path: Path) -> Configuration:
    root, _, content, _, revision = _current(path)
    installed = AbstractAITool.detect_installed()
    source, revision = _displayed(root, content, revision, installed)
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


def _intended(source: bytes, patch: dict[str, JsonValue]) -> tuple[bool, DeliveryConfig]:
    """Check the intended change independently of YAML comments, aliases and formatting."""
    original = yaml.safe_load(source)
    # Shared YAML anchors must not propagate an edit to unrelated model tiers.
    try:
        expected = json.loads(json.dumps(original))
    except (TypeError, ValueError):
        raise ConfigError("Use ordinary YAML values or edit .wade.yml directly.") from None
    _merge(expected, patch)
    config = parse_settings(json.dumps(expected, ensure_ascii=False).encode())
    return expected != original, config


def _render(source: bytes, patch: dict[str, JsonValue]) -> bytes:
    changed, config = _intended(source, patch)
    validate_review_requirements(config)
    if not changed:
        return source
    provider = patch.get("provider")
    if isinstance(provider, dict) and "status_aliases" in provider:
        try:
            validate_mapping(config.provider)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    editor = YAML(typ="rt")
    editor.preserve_quotes = True
    editor.version = (1, 1)
    text = source.decode()
    editor.width = max(100, *(len(line) for line in text.splitlines()))
    if re.search(r"^( *)[\w_-]+:[^\S\n]*(?:#[^\n]*)?\r?\n\1  - ", text, re.M):
        editor.indent(mapping=2, sequence=4, offset=2)
    try:
        tree = editor.load(text)
        _merge(tree, patch)
        stream = StringIO()
        editor.dump(tree, stream)
        rendered = stream.getvalue().removeprefix("%YAML 1.1\n---\n")
        if "\r\n" in text:
            rendered = rendered.replace("\n", "\r\n")
        result = rendered.encode()
    except (YAMLError, TypeError, ValueError):
        raise ConfigError("Cannot preserve this YAML. Edit .wade.yml directly.") from None
    if parse_settings(result) != config:
        raise ConfigError("Editing this YAML would change other settings. Edit .wade.yml directly.")
    return result


def _id(proposal: Proposal) -> str:
    return hashlib.sha256(proposal.model_dump_json(exclude_none=True).encode()).hexdigest()[:20]


def _command(key: str) -> str:
    return shlex.join([sys.executable, "-I", "-m", "wade", "config", "apply", key])


def validate_revision(path: Path, revision: str) -> None:
    root, _, current, _, actual = _current(path)
    if _displayed(root, current, actual)[1] != revision:
        raise ConfigError(_STALE)


def draft(path: Path, edit: Edit) -> DeliveryConfig:
    """What the editor shows right now. Nothing is stored, and nothing may run from it."""
    root, _, current, _, revision = _current(path)
    source, displayed = _displayed(root, current, revision)
    if edit.revision != displayed:
        raise ConfigError(_STALE)
    return user_defaults.resolve(_intended(source, edit.patch)[1], user_defaults.read(root))


def propose(path: Path, edit: Edit, *, from_editor: bool = False) -> Comparison:
    """Store only the latest preview in this clone. No command runs or files are approved."""
    root, common, current, _, revision = _current(path)
    source, displayed = _displayed(root, current, revision)
    if edit.revision is not None and edit.revision != displayed:
        raise ConfigError(_STALE)
    if current is None and not from_editor:
        # CLI proposals can explicitly request a different starter tool.
        ai = edit.patch.get("ai")
        name = ai.get("default_tool") if isinstance(ai, dict) else None
        if isinstance(name, str):
            source = _initial(root, AIToolID(name))
    result = _render(source, edit.patch)
    if current == result and not from_editor:
        raise ConfigError("No settings changed.")
    session = None if from_editor else os.environ.get(SETUP_SESSION)
    proposal = Proposal(revision=revision, content=result.decode(), session=session)
    raw = proposal.model_dump_json(exclude_none=True).encode()
    if len(raw) > safe_state.MAX_STATE_FILE_BYTES or not safe_state.atomic_write_state_file(
        common, _FOLDER, _PREVIEW, raw
    ):
        raise ConfigError("Cannot store this settings preview. Check the size and Git directory.")
    key = _id(proposal)
    return Comparison(
        id=key, diff=_diff(current, proposal) or proposal.content, command=_command(key)
    )


def guided_preview(common: Path, session: str) -> str | None:
    """Never offer an unrelated CLI or editor draft when the assistant exits."""
    raw = safe_state.read_state_file(common, _FOLDER, _PREVIEW)
    if not raw:
        return None
    try:
        proposal = Proposal.model_validate_json(raw)
    except ValueError:
        return None
    return _id(proposal) if proposal.session == session else None


def _diff(current: bytes | None, proposal: Proposal) -> str:
    return "\n".join(
        difflib.unified_diff(
            (current or b"").decode().splitlines(),
            proposal.content.splitlines(),
            fromfile=CONFIG_FILENAME if current else "/dev/null",
            tofile=CONFIG_FILENAME,
            lineterm="",
        )
    )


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
        defaults_revision=user_defaults.read(root).revision,
    )
    show(f"Local settings · {root / CONFIG_FILENAME}\n{proposal.content}")
    if current is not None and content != current:
        show(_diff(current, proposal))
    return project_setup.save_setup(
        setup,
        draft_only=False,
        replace=current if current != content else None,
        continuation=_command(key),
    )

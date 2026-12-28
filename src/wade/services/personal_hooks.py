"""Manage only WADE's entries in personal host configuration, outside Git checkouts."""

from __future__ import annotations

import json
import os
import shlex
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from crossby.ai_tools import AbstractAITool
from crossby.hooks import SHELL_TOOL_NAMES

from wade.models.activity import PR_TOOL_PATTERN, Host, HostInstall
from wade.services.personal import PersonalError
from wade.utils.filelock import file_lock

_FILES: dict[Host, str] = {
    "claude": ".claude/settings.json",
    "codex": ".codex/hooks.json",
    "cursor": ".cursor/hooks.json",
}
_EVENTS = {"SessionStart": "session_start", "PostToolUse": "post_tool_use", "Stop": "stop"}
_STATUS = {
    "SessionStart": "WADE · Loading workspace context",
    "PostToolUse": "WADE · Recording activity",
    "Stop": "WADE · Checking task updates",
}
_CURSOR = {
    "sessionStart": "session_start",
    "afterFileEdit": "afterFileEdit",
    "afterShellExecution": "afterShellExecution",
    "afterMCPExecution": "afterMCPExecution",
    "stop": "stop",
}


def detected() -> tuple[HostInstall, ...]:
    tools = AbstractAITool.detect_installed()
    result = []
    # Save the matcher we actually installed. Crossby can add shell tools
    # between setup and opt-out without changing ownership of the old row.
    shells = "|".join(sorted(SHELL_TOOL_NAMES | {"Bash", "PowerShell"}))
    matcher = f"^(Edit|MultiEdit|Write|NotebookEdit|apply_patch|{shells}|{PR_TOOL_PATTERN})$"
    for host, filename in _FILES.items():
        file = Path.home() / filename
        if host == "codex" and os.environ.get("CODEX_HOME"):
            file = Path(os.environ["CODEX_HOME"]) / file.name
        if host == "claude" and os.environ.get("CLAUDE_CONFIG_DIR"):
            file = Path(os.environ["CLAUDE_CONFIG_DIR"]) / file.name
        if host not in tools and not file.parent.is_dir():
            continue
        caps = AbstractAITool.get(host).capabilities()
        if not (caps.supports_session_start_hook and caps.supports_stop_hook):
            continue
        # Keep this interpreter (including a development venv) even when the
        # user opens a host with a different PATH or repository-local imports.
        command = shlex.join([sys.executable, "-I", "-m", "wade.hooks.activity", host])
        result.append(
            HostInstall(
                host=host,
                file=file,
                command=command,
                post_matcher=None if host == "cursor" else matcher,
            )
        )
    return tuple(result)


def _rows(install: HostInstall, *, legacy: bool = False) -> dict[str, dict[str, Any]]:
    cursor = install.host == "cursor"
    rows: dict[str, dict[str, Any]] = {}
    for name, event in (_CURSOR if cursor else _EVENTS).items():
        command = f"{install.command} {event}"
        if cursor:
            rows[name] = {"command": command, "timeout": 5}
        else:
            handler = {"type": "command", "command": command, "timeout": 5}
            if not legacy:
                handler["statusMessage"] = _STATUS[name]
            entry: dict[str, Any] = {"hooks": [handler]}
            if event == "post_tool_use" and install.post_matcher:
                entry["matcher"] = install.post_matcher
            rows[name] = entry
    return rows


def _read(file: Path) -> bytes | None:
    if not file.is_absolute() or file.is_symlink() or file.parent.is_symlink():
        raise PersonalError("Expected a regular host settings file.")
    if not file.exists():
        return None
    if not file.is_file():
        raise PersonalError("Expected a regular host settings file.")
    return file.read_bytes()


def _save(file: Path, content: bytes | None, settings: dict[str, Any]) -> None:
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write((json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode())
    try:
        if _read(file) != content:
            raise PersonalError("Host settings changed. Repeat registration.")
        pending.replace(file)
    finally:
        pending.unlink(missing_ok=True)


def _unique_settings(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise PersonalError("Duplicate JSON keys in host settings. Resolve them before retrying.")
    return values


def update_host(old: HostInstall | None, new: HostInstall | None) -> None:
    """Preserve unrelated rows and leave a modified WADE handler intact."""
    install = new or old
    if install is None:
        return
    path = install.file
    with file_lock(path, create_parent=False):
        original = _read(path)
        settings = (
            json.loads(original, object_pairs_hook=_unique_settings) if original is not None else {}
        )
        if not isinstance(settings, dict) or not isinstance(settings.get("hooks", {}), dict):
            raise PersonalError("Unexpected hooks configuration.")
        if new and new.host == "codex":
            raw = _read(path.with_name("config.toml"))
            flags = tomllib.loads(raw.decode()).get("features", {}) if raw else {}
            if not isinstance(flags, dict) or flags.get("hooks", flags.get("codex_hooks")) is False:
                raise PersonalError(
                    "Codex hooks are disabled. Enable them in Codex to collect activity."
                )
        if new and settings.get("disableAllHooks"):
            raise PersonalError("Host hooks are disabled.")
        if install.host == "cursor" and settings.get("version", 1) != 1:
            raise PersonalError("Unsupported Cursor hooks version.")
        hooks = settings.setdefault("hooks", {})
        changed = False
        if new and new.host == "cursor" and "version" not in settings:
            settings["version"] = 1
            changed = True

        previous = _rows(old) if old else {}
        desired = _rows(new) if new else {}
        # Older registrations have no statusMessage. Only an exact generated
        # row for the recorded or requested interpreter and matcher belongs to us.
        known = [previous, desired]
        for item in (old, new):
            if item and item.host != "cursor":
                known.append(_rows(item, legacy=True))
        for event in previous | desired:
            entries = hooks.get(event, [])
            if not isinstance(entries, list):
                raise PersonalError(f"Unexpected {event} configuration.")
            owned = [rows[event] for rows in known if event in rows]
            updated = [entry for entry in entries if entry not in owned]
            if event in desired:
                if any(" -m wade.hooks.activity " in json.dumps(e) for e in updated):
                    raise PersonalError(
                        "Found a modified WADE hook. Check its command before updating."
                    )
                # Replace in place, collapsing duplicates without reordering other hooks.
                index = next((i for i, row in enumerate(entries) if row in owned), len(entries))
                updated.insert(index, desired[event])
            if updated == entries:
                continue
            if updated:
                hooks[event] = updated
            else:
                del hooks[event]
            changed = True
        if changed:
            _save(path, original, settings)

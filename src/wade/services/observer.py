"""Collect positive host evidence. A command's text alone proves no GitHub action."""

from __future__ import annotations

import json
import re
import shlex
from collections import defaultdict
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from crossby.hooks import SHELL_TOOL_NAMES, HookEvent

from wade.git.activity import locate
from wade.git.checkout import origin_repository, snapshot
from wade.models.activity import Evidence, Host, Location, Registry
from wade.services.activity import reconcile, record, visible_event
from wade.services.personal import exclusions, observes, registration, registry, visible_snapshot

_EDITS = {"edit", "multiedit", "write", "notebookedit", "apply_patch"}
_PATCH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)


def _outcome(raw: dict[str, Any]) -> bool | None:
    """Explicit failure wins over any positive outer wrapper."""
    confirmed = False
    for data in (raw, raw.get("tool_response"), raw.get("tool_output"), raw.get("result")):
        if isinstance(data, str):
            if data.startswith("Success. Updated the following files:"):
                confirmed = True
            elif re.match(
                r"(?i)^(error|failed|denied|cancelled|apply_patch verification failed)", data
            ):
                return False
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("metadata"), dict):
            code = data["metadata"].get("exit_code")
            if code is not None:
                if isinstance(code, bool) or code not in (0, "0"):
                    return False
                confirmed = True
        if any(data.get(k) for k in ("error", "is_error", "isError", "interrupted", "denied")):
            return False
        status = str(data.get("status", "")).lower()
        if data.get("success") is False or status in (
            "failed",
            "failure",
            "error",
            "denied",
            "cancelled",
            "canceled",
            "rejected",
        ):
            return False
        if data.get("success") is True or status in ("success", "succeeded"):
            confirmed = True
        for key in ("exit_code", "exitCode", "returncode", "return_code", "exit_status"):
            if data.get(key) is not None:
                if isinstance(data[key], bool) or data[key] not in (0, "0"):
                    return False
                confirmed = True
    return True if confirmed else None


def _paths(host: Host, event: HookEvent, outcome: bool | None) -> set[str]:
    if event.event == "afterFileEdit" and host == "cursor":
        return {event.file_path} if event.file_path else set()
    if event.event != "post_tool_use" or event.tool_name not in _EDITS:
        return set()
    # Claude fires PostToolUse after success. Codex patches can carry failures
    # on the same event, so require a result. Never infer paths from shell text.
    if not outcome and (host != "claude" or event.tool_name == "apply_patch"):
        return set()
    data = event.raw.get("tool_input") or event.raw.get("toolInput") or {}
    if not isinstance(data, dict):
        return set()
    if event.tool_name == "apply_patch":
        patch = (
            data.get("input") or data.get("patch") or data.get("command") or event.raw.get("patch")
        )
        return set(_PATCH.findall(patch)) if isinstance(patch, str) else set()
    paths = {event.file_path} if event.file_path else set()
    edits = data.get("edits")
    for edit in edits if isinstance(edits, list) else []:
        if isinstance(edit, dict) and isinstance(edit.get("file_path"), str):
            paths.add(edit["file_path"])
    return paths


def _cwd(event: HookEvent) -> Path | None:
    data = event.raw.get("tool_input")
    if isinstance(data, dict):
        workdir = data.get("workdir")
        if isinstance(workdir, str) and workdir:
            if Path(workdir).is_absolute():
                return Path(workdir)
            return Path(event.cwd) / workdir if event.cwd else None
    if event.cwd and Path(event.cwd).is_absolute():
        return Path(event.cwd)
    roots = event.raw.get("workspace_roots")
    if isinstance(roots, list) and len(roots) == 1 and isinstance(roots[0], str):
        root = Path(roots[0])
        if root.is_absolute():
            return root
    return None


def _pr_number(event: HookEvent, root: Path, outcome: bool | None) -> int | None:
    # Only request a refresh. A provider read must still verify the PR and state.
    if event.event not in ("post_tool_use", "afterShellExecution", "afterMCPExecution"):
        return None
    if event.command:
        if event.tool_name not in SHELL_TOOL_NAMES and event.event != "afterShellExecution":
            return None
        if re.search(r"[;&|$<>\x60\n]", event.command):
            return None
        args = shlex.split(event.command)
        if (
            args[:2] != ["gh", "pr"]
            or len(args) < 3
            or args[2] not in {"create", "ready", "merge", "edit"}
        ):
            return None
        if any(
            a in ("--help", "-h", "--dry-run", "--web") or a.startswith(("-R", "--repo"))
            for a in args
        ):
            return None
        if outcome and args[2] != "create" and len(args) > 3 and args[3].isdecimal():
            return int(args[3])
    elif not re.fullmatch(
        r"(?:mcp__.+__)?(?:create|update|merge)_pull_request", event.tool_name or ""
    ):
        return None
    # Hosts often return a PR URL instead of a separate shell exit code.
    response = (
        event.raw.get("tool_response")
        or event.raw.get("tool_output")
        or event.raw.get("result")
        or event.raw.get("output")
    )
    if isinstance(response, list) and len(response) == 1 and isinstance(response[0], dict):
        response = response[0].get("text")
    if response is None:
        response = event.raw.get("result_json")
    if isinstance(response, str) and response.lstrip().startswith("{"):
        response = json.loads(response)
    if isinstance(response, dict):
        if response.get("isError") or response.get("merged") is False:
            return None
        response = response.get("html_url") or response.get("url") or response.get("stdout")
    if isinstance(response, str):
        match = re.fullmatch(r"https://([^/]+/[^/]+/[^/]+)/pull/([1-9][0-9]*)", response.strip())
        if match and match[1].lower() == origin_repository(root):
            return int(match[2])
    return None


def _edits(
    state: Registry, host: Host, paths: set[str], cwd: Path | None, call: str, now: datetime
) -> None:
    groups: dict[Location, set[str]] = defaultdict(set)
    for name in paths:
        if not name or "\0" in name or (not Path(name).is_absolute() and not cwd):
            continue
        # A broken worktree or unreadable project must not silence the rest
        # of a patch spanning several repositories.
        with suppress(OSError, ValueError, RuntimeError):
            target = ((cwd or Path("/")) / name).resolve()
            place = locate(target.parent)
            if place:
                groups[place].add(target.relative_to(place.path).as_posix())
    for location, names in groups.items():
        project = registration(location.common_dir, state)
        if project and project.hooks:
            edit = Evidence(
                kind="edit", at=now, source=host, location=location, paths=tuple(sorted(names))
            )
            with suppress(OSError, ValueError):
                item = visible_event(edit, exclusions(project))
                if item:
                    record(item, call=call)


def observe(host: Host, event: HookEvent) -> str | None:
    state = registry()
    if not state.enabled or not state.projects:
        return None
    cwd = _cwd(event)
    now = datetime.now(UTC)
    session = event.raw.get("session_id") or event.raw.get("conversation_id") or ""
    call_id = event.raw.get("tool_use_id") or event.raw.get("tool_call_id") or ""
    call = f"{session}:{call_id}"
    outcome = None
    if event.event not in ("session_start", "stop"):
        outcome = _outcome(event.raw)
        if outcome is False:
            return None
        paths = _paths(host, event, outcome)
        if paths:
            _edits(state, host, paths, cwd, call, now)
            return None
    location = locate(cwd) if cwd else None
    if not location:
        return None
    project = registration(location.common_dir, state)
    if not project or not project.hooks:
        return None
    rules = exclusions(project)
    if not observes(location, rules):
        return None
    if event.event not in ("session_start", "stop"):
        try:
            number = _pr_number(event, location.path, outcome)
        except ValueError:  # Unparseable shell quoting or incomplete host JSON.
            return None
        if not number:
            return None
        record(
            Evidence(kind="pr_action", at=now, source=host, location=location, pr=number), call=call
        )
    elif event.event == "stop":
        record(Evidence(kind="stop", at=now, source=host, location=location), call=call)
        reconcile(location, rules, now - timedelta(days=1))
    else:
        from wade.services.continuity import checkpoints

        live = visible_snapshot(snapshot(location.path), rules)
        place = location.model_copy(update={"head": live.checkout.head})
        record(Evidence(kind="start", at=now, source=host, location=place), call=call)
        for item in checkpoints(place.common_dir, notices=[]):
            saved = item.snapshot.checkout
            if (
                saved.path == place.path
                and saved.branch == place.branch
                and (place.branch or saved.head == place.head)
            ):
                return "WADE has a parked checkpoint here. Use wade resume to inspect it."
        if live.changes:
            return f"WADE found {len(live.changes)} changed paths. Use wade park to save a handoff."
    return None

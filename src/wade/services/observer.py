"""Collect positive host evidence. A command's text alone proves no GitHub action."""

from __future__ import annotations

import json
import re
import shlex
from collections import defaultdict
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from crossby.hooks import SHELL_TOOL_NAMES, HookEvent

from wade.git.activity import locate
from wade.git.checkout import origin_repository, snapshot
from wade.git.delivery import local_default, primary_tip
from wade.git.repo import GitError
from wade.models.activity import PR_TOOL_PATTERN, Evidence, Exclusions, Host, Location, Registry
from wade.services import associations, reminders
from wade.services.activity import reconcile, record, visible_event
from wade.services.personal import exclusions, observes, registration, registry, visible_snapshot

_EDITS = {"edit", "multiedit", "write", "notebookedit", "apply_patch"}
_PR_URL = re.compile(r"https://([^/]+/[^/]+/[^/]+)/pull/([1-9][0-9]*)")
_PATCH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)


def _responses(raw: dict[str, Any]) -> Iterator[object]:
    """The same result can arrive as an object, JSON text or MCP text content."""
    for key in ("tool_response", "tool_output", "result", "output", "result_json"):
        value = raw.get(key)
        if value is None:
            continue
        for part in value if isinstance(value, list) else [value]:
            if isinstance(part, dict) and "text" in part:
                yield part
                part = part["text"]
            if isinstance(part, str) and part.lstrip().startswith("{"):
                with suppress(json.JSONDecodeError):
                    part = json.loads(part)
            yield part
            if isinstance(part, dict) and isinstance(part.get("structuredContent"), dict):
                yield part["structuredContent"]


def _outcome(raw: dict[str, Any]) -> bool | None:
    """Explicit failure wins over any positive outer wrapper."""
    confirmed = False
    for data in (raw, *_responses(raw)):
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
        for key in (
            "exit_code",
            "exitCode",
            "returncode",
            "returnCode",
            "return_code",
            "exit_status",
        ):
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
        return set(_PATCH.findall(patch.replace("\r\n", "\n"))) if isinstance(patch, str) else set()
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
            if event.cwd and Path(event.cwd).is_absolute():
                return Path(event.cwd) / workdir
            return None
    if event.cwd and Path(event.cwd).is_absolute():
        return Path(event.cwd)
    roots = event.raw.get("workspace_roots")
    if isinstance(roots, list) and len(roots) == 1 and isinstance(roots[0], str):
        root = Path(roots[0])
        if root.is_absolute():
            return root
    return None


def _pr_action(
    host: Host, event: HookEvent, place: Location, outcome: bool | None
) -> tuple[int, str] | None:
    # Only request a refresh. A provider read must still verify the PR and state.
    if event.event not in ("post_tool_use", "afterShellExecution", "afterMCPExecution"):
        return None
    command = event.command
    data = event.raw.get("tool_input") or event.raw.get("toolInput")
    if not command and event.tool_name == "exec_command" and isinstance(data, dict):
        command = data.get("cmd")
    if isinstance(command, str) and command:
        if event.tool_name not in SHELL_TOOL_NAMES and event.event != "afterShellExecution":
            return None
        if re.search(r"[;&|$<>\x60\n]", command):
            return None
        args = shlex.split(command)
        if args[:2] != ["gh", "pr"] or len(args) < 3 or args[2] not in {"create", "ready", "merge"}:
            return None
        action = "draft" if args[2] == "ready" and "--undo" in args else args[2]
        if any(
            a in ("--help", "-h", "--dry-run", "--web", "--auto", "--disable-auto")
            or a.startswith(("-R", "--repo"))
            for a in args
        ):
            return None
        # Claude's successful Bash callback can have streams but no exit
        # code, including an empty stdout for gh pr ready.
        result = event.raw.get("tool_response")
        if (
            host == "claude"
            and event.event == "post_tool_use"
            and isinstance(result, dict)
            and result.get("interrupted") is False
            and isinstance(result.get("stdout"), str)
            and result.get("stderr") == ""
        ):
            outcome = True
        if outcome and args[2] != "create":
            for arg in args[3:]:
                if arg.isascii() and arg.isdecimal():
                    number = int(arg)
                    return (number, action) if number else None
                if url := _PR_URL.fullmatch(arg):
                    if url[1].lower() == origin_repository(place.path):
                        return int(url[2]), action
                    return None
                if arg not in {
                    "--squash",
                    "--merge",
                    "--rebase",
                    "--delete-branch",
                    "--undo",
                }:
                    break
            else:
                # Branch deletion can leave the hook on a different branch.
                # Don't use the base branch's task for a selector-free merge.
                link = None if "--delete-branch" in args else associations.read(place)
                if link and link.pr and link.pr.repository == origin_repository(place.path):
                    return link.pr.number, action
    else:
        method = re.fullmatch(PR_TOOL_PATTERN, event.tool_name or "")
        if not method:
            return None
        action = method[1].partition("_")[0]
        if action == "mark":
            action = "ready"
        elif action == "convert":
            action = "draft"
        elif action == "update":
            if not isinstance(data, dict) or not isinstance(data.get("draft"), bool):
                return None
            action = "draft" if data["draft"] else "ready"
    # Hosts often return a PR URL instead of a separate shell exit code.
    matches = set()
    for response in _responses(event.raw):
        if isinstance(response, dict):
            if action == "merge" and response.get("merged") is False:
                return None
            if action == "merge" and response.get("merged") is True and isinstance(data, dict):
                repo = data.get("repository_full_name") or data.get("repo_full_name")
                if not repo and data.get("owner") and data.get("repo"):
                    repo = f"{data['owner']}/{data['repo']}"
                value = str(
                    data.get("pr_number") or data.get("pullNumber") or data.get("pull_number")
                )
                if isinstance(repo, str) and re.fullmatch(r"[1-9][0-9]*", value):
                    matches.add(("github.com/" + repo.lower(), int(value)))
            response = response.get("html_url") or response.get("url") or response.get("stdout")
        if isinstance(response, str):
            # Without an exit status, only a standalone URL is positive evidence.
            for line in response.splitlines() if outcome else [response]:
                match = _PR_URL.fullmatch(line.strip())
                if match:
                    matches.add((match[1].lower(), int(match[2])))
    if len(matches) == 1:
        repository, number = matches.pop()
        if repository == origin_repository(place.path):
            return number, action
    return None


def _pr_source(place: Location, number: int, rules: Exclusions) -> Location:
    # gh pr merge --delete-branch can switch back to the base *before* the
    # post-tool hook fires. Only a unique pinned link in this checkout wins.
    link = associations.read(place)
    if link and link.pr and link.pr.number == number:
        return place
    notices: list[str] | None = None if rules.tasks or rules.lists else []
    matches = [
        saved
        for saved in associations.saved_links(place.common_dir, notices=notices)
        if saved.pr
        and saved.pr.number == number
        and saved.pr_node_id
        and saved.checkout.path == place.path
        and saved.checkout.branch
    ]
    if len(matches) == 1 and matches[0].checkout.repository == origin_repository(place.path):
        return place.model_copy(update={"branch": matches[0].checkout.branch})
    return place


def _edits(
    state: Registry,
    host: Host,
    paths: set[str],
    cwd: Path | None,
    call: str,
    now: datetime,
    session: str,
) -> str | None:
    hint = None
    groups: dict[Location, set[str]] = defaultdict(set)
    for name in paths:
        if not name or "\0" in name or (not Path(name).is_absolute() and not cwd):
            continue
        # A broken worktree or unreadable project must not silence the rest
        # of a patch spanning several repositories.
        with suppress(OSError, ValueError, RuntimeError):
            target = ((cwd or Path("/")) / name).resolve()
            place = locate(target.parent, state.projects)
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
                if item and record(item, call=call):
                    note = reminders.check(
                        project,
                        location,
                        session,
                        now,
                        paths=item.paths,
                        deliver=not hint and host != "cursor",
                    )
                    hint = hint or note
    return hint


def observe(host: Host, event: HookEvent) -> str | None:
    state = registry()
    if not state.enabled or not state.projects:
        return None
    cwd = _cwd(event)
    now = datetime.now(UTC)
    session = event.raw.get("session_id") or event.raw.get("conversation_id") or ""
    call_id = event.raw.get("tool_use_id") or event.raw.get("tool_call_id") or ""
    call = f"{session}:{call_id}"
    session = f"{host}:{session}"
    outcome = None
    if event.event not in ("session_start", "stop"):
        outcome = _outcome(event.raw)
        if outcome is False:
            return None
        paths = _paths(host, event, outcome)
        if paths:
            return _edits(state, host, paths, cwd, call, now, session)
    location = locate(cwd, state.projects) if cwd else None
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
            signal = _pr_action(host, event, location, outcome)
        except ValueError:  # Unparseable shell quoting or incomplete host JSON.
            return None
        if not signal:
            return None
        number, action = signal
        source = _pr_source(location, number, rules)
        if not observes(source, rules):
            return None
        if record(
            Evidence(kind="pr_action", at=now, source=host, location=source, pr=number),
            call=f"{call}:{action}",
        ):
            link = associations.read(source)
            if link and link.task and (not link.pr or link.pr.number == number):
                return reminders.check(
                    project,
                    location,
                    session,
                    now,
                    pr=number,
                    action=action,
                    deliver=host == "claude",
                    source_branch=source.branch if source != location else None,
                )
    elif event.event == "stop":
        record(Evidence(kind="stop", at=now, source=host, location=location), call=call)
        # Missing author identity should not swallow a pending PR reminder.
        committed = None
        with suppress(GitError, ValueError, OSError):
            commits = reconcile(location, rules, now - timedelta(days=1), include_existing=True)
            if commits and location.branch not in {"main", "master", local_default(location.path)}:
                tip = primary_tip(location.path)
                if any(item.location.head == tip for item in commits):
                    committed = tip
        if event.stop_hook_active:
            return None
        return reminders.check(project, location, session, now, committed=committed)
    else:
        from wade.services.continuity import has_checkpoint

        live = visible_snapshot(snapshot(location.path), rules)
        if (
            live.checkout.common_dir != location.common_dir
            or live.checkout.branch != location.branch
        ):
            return None
        place = location.model_copy(update={"head": live.checkout.head})
        record(Evidence(kind="start", at=now, source=host, location=place), call=call)
        with suppress(OSError, ValueError):
            if reminders.muted(place, now):
                return None
        from wade.services.delivery import records

        with suppress(records.DeliveryError):
            if any(
                run.checkout == location.path
                and run.branch == location.branch
                and run.phase != "published"
                for run in records.history(location.common_dir)
            ):
                return "WADE has an active delivery here. Run wade status --repo . to inspect it."
        note = ""
        if has_checkpoint(live.checkout):
            note = "WADE has a parked checkpoint here. Use wade resume to inspect it."
        elif live.changes:
            note = f"WADE found {len(live.changes)} changed paths. Use wade park to save a handoff."
        with suppress(OSError, ValueError):
            if hint := reminders.check(project, place, session, now):
                note = f"{note} {hint}".strip()
        return note or None
    return None

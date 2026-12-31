"""Optional read-only comparison, with a separate decision per proposed task."""

from __future__ import annotations

import shlex
import subprocess
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from crossby import api
from crossby.models.ai import AIToolID

from wade.config.loader import ConfigError
from wade.git import scope
from wade.git.checkout import snapshot
from wade.models.activity import Exclusions, Location
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, Snapshot
from wade.models.daily import ScopeReminder, TaskFact
from wade.models.run import Attempt
from wade.models.scope import Comparison, FollowUp, ScopeCheck, Suggestion
from wade.models.task import format_task_ref
from wade.providers import delivery as github
from wade.providers.markdown import MarkdownProviderError
from wade.services import approval, associations, delivery_preview, personal, scope_inputs
from wade.services.delivery import gates, planned_tasks, runtime
from wade.services.scope_inputs import Destination, Evidence
from wade.utils import safe_state
from wade.utils.filelock import file_lock
from wade.utils.http import APIError
from wade.utils.process import CommandError

_FOLDER = ("delivery", "scope-checks")
_CREATIONS = ("delivery", "follow-ups")
_ERRORS = (
    ConfigError,
    OSError,
    ValueError,
    APIError,
    httpx.HTTPError,
    MarkdownProviderError,
    CommandError,
    subprocess.TimeoutExpired,
    KeyError,
    TypeError,
)


def _guard(place: Checkout, preview: bool) -> AbstractContextManager[None]:
    # Readers see the last atomic save even when a terminal is waiting for input.
    if preview:
        return nullcontext()
    path = place.common_dir / ".wade" / Path(*_FOLDER) / associations.filename(place)
    return file_lock(path, create_parent=False, blocking=False)


def now() -> datetime:
    return datetime.now(UTC)


def _load(place: Checkout | Location) -> ScopeCheck | None:
    try:
        data = safe_state.read_state_file_strict(
            place.common_dir, _FOLDER, associations.filename(place)
        )
        check = ScopeCheck.model_validate_json(data)
    except (safe_state.StateFileError, ValueError) as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise ValueError(
            "Cannot read the previous scope check. Inspect its local record."
        ) from None
    if check.checkout.common_dir != place.common_dir or associations.filename(
        check.checkout
    ) != associations.filename(place):
        raise ValueError("The scope check belongs to a different checkout.")
    return check


def _save(check: ScopeCheck) -> None:
    place = check.checkout
    if not safe_state.atomic_write_state_file(
        place.common_dir, _FOLDER, associations.filename(place), check.model_dump_json().encode()
    ):
        raise ValueError("Cannot save this scope check. Inspect the Git directory.")


def _ask(evidence: Evidence) -> Comparison:
    check = evidence.check
    person = check.reviewer
    if not person:
        raise ValueError("Choose a reviewer with --tool or configure ai.default_tool.")
    with TemporaryDirectory(prefix="wade-scope-") as temp:
        patch = Path(temp).resolve() / "scope.diff"
        patch.write_bytes(evidence.patch)
        request = runtime.request(
            person,
            check.checkout.path,
            evidence.prompt + f"\nComplete visible patch: {patch}",
            schema=Comparison,
            readable_dirs=(patch.parent,),
            timeout_seconds=evidence.timeout_seconds,
            inspection_range=evidence.inspection_range,
        )
        runtime.check_review(request)
        attempt = Attempt(
            stage="scope_check",
            material=check.inputs,
            participant=person,
            head=check.checkout.head,
            outcome="failed",
        )
        try:
            result = api.ask(request)
            if result.usage:
                attempt.usage = api.RunUsage.model_validate(
                    result.usage.model_dump(exclude={"complete"})
                )
            comparison = runtime.structured(result, person, Comparison)
            if not comparison.summary.strip():
                raise ValueError("Missing comparison summary.")
            attempt.outcome = "succeeded"
            runtime.warn_denials(attempt, result)
            check.warning = attempt.warning
            return comparison
        except api.AskError as exc:
            raise ValueError(f"Could not compare the work with {person.tool}.") from exc
        finally:
            attempt.finished = now()
            runtime.record_usage(evidence.root, check.checkout.path, attempt)


def describe(check: ScopeCheck) -> str:
    tool = check.reviewer
    reviewer = (
        " / ".join(filter(None, (tool.tool, tool.model, tool.effort)))
        if tool
        else "select with --tool"
    )
    return "\n".join(
        [
            f"Task {check.task.task_id} · {check.title}",
            f"{check.checkout.branch or 'detached'} against {check.base} · {reviewer}",
            *check.documents,
            "Files · " + (", ".join(map(repr, check.paths)) or "no visible changes"),
            *(
                ["Partial evidence. Some changes or requirements are unavailable."]
                if check.partial
                else []
            ),
            f"Follow-ups · {check.destination}",
            *([check.warning] if check.warning else []),
        ]
    )


def command(check: ScopeCheck, *options: str) -> str:
    return shlex.join(["wade", "scope-check", "--repo", str(check.checkout.path), *options])


def _current(check: ScopeCheck, *, tool: AIToolID | None = None, launch: bool = False) -> Evidence:
    live = scope_inputs.inspect(check.checkout.path, check.task.task_id, check.base, tool)
    if live.check.inputs != check.inputs or (launch and live.check.reviewer != check.reviewer):
        raise ValueError("The scope, checkout or destination changed. Run wade scope-check again.")
    return live


def compare(
    path: Path, task_id: str | None, base: str | None, reviewer: str | None, *, preview: bool
) -> ScopeCheck:
    tool = AIToolID(reviewer) if reviewer else None
    evidence = scope_inputs.inspect(path, task_id, base, tool)
    check = evidence.check
    place = check.checkout
    with _guard(place, preview):
        prior = _load(place)
        if (
            prior
            and prior.inputs == check.inputs
            and (not tool or prior.reviewer == check.reviewer)
        ):
            return prior
        if preview:
            return check
        args = ["--base", check.base, *(["--tool", tool] if tool else []), "--", check.task.task_id]
        if not approval.confirm_action(
            describe(check)
            + "\nSend the brief, linked text and visible changes for one read-only comparison "
            "with access to project files and Git history?",
            command(check, *args),
        ):
            return check
        _current(check, tool=tool, launch=True)
        result = _ask(evidence)
        _current(check)
        check.summary = result.summary
        previous = (
            {s.draft: s for s in prior.follow_ups} if prior and prior.inputs == check.inputs else {}
        )
        suggestions = []
        for draft in dict.fromkeys(result.follow_ups):
            state = _receipt(place, _token(check, draft))
            if state == b"verified":
                continue
            item = previous.get(draft) or Suggestion(
                id=gates.digest(check.inputs, draft.model_dump_json())[:12], draft=draft
            )
            item.pending = state == b"pending"
            suggestions.append(item)
        check.follow_ups = tuple(suggestions)
        _save(check)
        return check


def _token(check: ScopeCheck, draft: FollowUp) -> str:
    """A revised explanation or different checkout does not create a second task."""
    return "WADE-" + gates.digest(check.task, check.destination, draft.title, draft.body)[:24]


def _receipt(place: Checkout, token: str) -> bytes | None:
    try:
        value = safe_state.read_state_file_strict(place.common_dir, _CREATIONS, token)
    except safe_state.StateFileError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise ValueError("Cannot verify follow-up history.") from None
    if value not in (b"verified", b"pending"):
        raise ValueError("Invalid follow-up receipt.")
    return value


def _mark(place: Checkout, token: str, value: bytes) -> None:
    if not safe_state.atomic_write_state_file(place.common_dir, _CREATIONS, token, value):
        raise ValueError("Cannot save follow-up history.")


def _content(check: ScopeCheck, item: Suggestion) -> str:
    key = check.task
    token = _token(check, item.draft)
    marker = token if key.provider == ProviderID.CLICKUP else f"<!-- {token} -->"
    return "\n\n".join(
        (
            "## Complexity\n\n" + item.draft.complexity,
            item.draft.body,
            "Follow-up to " + format_task_ref(key.task_id, key.provider),
            marker,
        )
    )


def _publish(evidence: Destination, check: ScopeCheck, item: Suggestion) -> str:
    root, config = evidence.root, evidence.config.provider
    repo = check.task.scope if check.task.provider == ProviderID.GITHUB else None
    body = _content(check, item)
    draft = item.draft
    token = _token(check, draft)
    receipt = _receipt(check.checkout, token)
    if receipt == b"verified":
        item.dismissed = True
        item.pending = False
        _save(check)
        return "Already created this follow-up."
    item.pending = receipt == b"pending"
    key = planned_tasks.find_in(root, config, token, repo) if item.pending else None
    if not key:
        if item.pending:
            _current(check)
        repository_id = github.issue_repository(repo) if repo else None
        question = (
            (
                "No matching task found after interruption. Check the tracker before retrying.\n"
                if item.pending
                else ""
            )
            + f"Create one {draft.complexity} task in {check.destination}?\n"
            f"{draft.title}\n\n{body}\n\nEvidence · {draft.evidence}"
        )
        if not approval.confirm_action(question, command(check, "--create", item.id)):
            if item.pending:
                return "No retry. Check the tracker for the earlier request."
            item.dismissed = True
            _save(check)
            return "Dismissed. The tracker is unchanged."
        _current(check)
        if repo and github.issue_repository(repo) != repository_id:
            raise ValueError("The destination repository changed. Check the tracker.")
        if item.pending:
            key = planned_tasks.find_in(root, config, token, repo)
    if not key:
        _mark(check.checkout, token, b"pending")
        item.pending = True
        item.dismissed = False
        item.until = None
        _save(check)
        key = planned_tasks.create_in(
            root,
            config,
            draft.title,
            body,
            draft.complexity,
            repository=repo,
            repository_id=repository_id,
        )
    task, actual, _, list_id = delivery_preview.resolve_task(
        check.checkout, evidence.config, key.task_id
    )
    if (
        actual != key
        or actual == check.task
        or key.scope != check.task.scope
        or task.title != draft.title
        or task.body.split() != body.split()
        or task.complexity != draft.complexity
        or (key.provider == ProviderID.CLICKUP and list_id != config.settings["list_id"])
    ):
        raise ValueError("Cannot verify the created task.")
    _mark(check.checkout, token, b"verified")
    item.pending = False
    item.created = key
    _save(check)
    return f"Verified {key.provider} task {key.task_id} in {check.destination}."


def act(path: Path, identity: str, action: str, *, preview: bool) -> str:
    place = snapshot(path).checkout
    with _guard(place, preview):
        check = _load(place)
        item = next((i for i in check.follow_ups if i.id == identity), None) if check else None
        if not check or not item:
            raise ValueError("No matching suggestion on this checkout. Run wade scope-check.")
        if action != "create":
            if preview:
                return f"Would {action} this suggestion locally · {item.draft.title}"
            if item.created or (item.pending and action != "dismiss"):
                raise ValueError("Choose an open suggestion to snooze or dismiss.")
            was_pending = item.pending
            item.dismissed = action == "dismiss"
            item.until = None if item.dismissed else now() + timedelta(days=1)
            _save(check)
            if was_pending:
                return "Dismissed locally. Check the tracker for an earlier creation."
            return (
                "Dismissed" if item.dismissed else "Snoozed for one day"
            ) + ". The tracker is unchanged."
        # New edits must not prevent readback. Starting another write still
        # needs the original scope and a fresh decision.
        evidence = (
            scope_inputs.readback(place, check)
            if (item.pending or item.created) and not preview
            else _current(check)
        )
        if item.created:
            return f"Already created task {item.created.task_id}."
        if preview:
            return f"{check.destination} · {item.draft.title}\n{_content(check, item)}"
        try:
            path_key = place.common_dir / ".wade" / Path(*_CREATIONS) / _token(check, item.draft)
            with file_lock(path_key, create_parent=False, blocking=False):
                return _publish(evidence, check, item)
        except _ERRORS as exc:
            if isinstance(exc, (approval.NeedsTerminalError, BlockingIOError)):
                raise
            if item.pending:
                raise ValueError(
                    "Creation unconfirmed. Check the tracker and reconcile with "
                    f"{command(check, '--create', identity)}."
                ) from None
            if isinstance(exc, ValueError):
                raise
            raise ValueError("Cannot verify the destination. Check tracker access.") from None


def reminders(state: Snapshot, task: TaskFact, rules: Exclusions) -> tuple[ScopeReminder, ...]:
    place = state.checkout
    check = _load(place)
    if (
        not check
        or check.task != task.key
        or task.closed
        or task.list_id != check.list_id
        or check.checkout.head != place.head
        or check.checkout.repository != place.repository
        or check.title != task.title
        or check.visibility != gates.digest(rules)
        or scope.local_stamp(state, check.paths) != check.local
        or any(not personal.included(p, rules) for p in check.paths)
    ):
        return ()
    return tuple(
        ScopeReminder(
            title=s.draft.title,
            evidence=s.draft.evidence,
            command=command(check, "--create", s.id),
            id=s.id,
        )
        for s in check.follow_ups
        if not (s.created or s.dismissed or (s.until and s.until > now()))
    )

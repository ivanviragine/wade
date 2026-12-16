"""Optional read-only comparison, with a separate decision per proposed task."""

from __future__ import annotations

import shlex
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from crossby import api
from crossby.models.ai import AIToolID

from wade.git import scope
from wade.git.checkout import snapshot
from wade.models.activity import Exclusions, Location
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, Snapshot
from wade.models.daily import ScopeReminder, TaskFact
from wade.models.run import Attempt
from wade.models.scope import Comparison, ScopeCheck, Suggestion
from wade.models.task import format_task_ref
from wade.providers import delivery as github
from wade.providers.markdown import MarkdownProviderError
from wade.services import approval, associations, delivery_preview, personal, scope_inputs
from wade.services.delivery import gates, planned_tasks, runtime
from wade.services.scope_inputs import Evidence
from wade.utils import safe_state
from wade.utils.filelock import file_lock
from wade.utils.http import APIError
from wade.utils.process import CommandError

_FOLDER = ("delivery", "scope-checks")
_ERRORS = (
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


def reviewer(tool: str | None) -> AIToolID | None:
    return AIToolID(tool) if tool else None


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
        request = runtime.request(person, Path(temp), evidence.prompt, schema=Comparison)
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
        ]
    )


def command(check: ScopeCheck, *options: str) -> str:
    return shlex.join(["wade", "scope-check", "--repo", str(check.checkout.path), *options])


def _current(
    check: ScopeCheck, *, receipt: bool = False, tool: AIToolID | None = None, launch: bool = False
) -> Evidence:
    live = scope_inputs.inspect(check.checkout.path, check.task.task_id, check.base, tool)
    if (
        live.check.agreement != check.agreement
        or (not receipt and live.check.inputs != check.inputs)
        or (launch and live.check.reviewer != check.reviewer)
    ):
        raise ValueError("The scope, checkout or destination changed. Run wade scope-check again.")
    return live


def compare(
    path: Path, task_id: str | None, base: str | None, tool: AIToolID | None, *, preview: bool
) -> ScopeCheck:
    evidence = scope_inputs.inspect(path, task_id, base, tool)
    check = evidence.check
    place = check.checkout
    with file_lock(
        place.common_dir / ".wade" / Path(*_FOLDER) / associations.filename(place),
        create_parent=False,
    ):
        prior = _load(place)
        if (
            prior
            and prior.inputs == check.inputs
            and (not tool or prior.reviewer == check.reviewer)
        ):
            return prior
        if preview:
            return check
        if prior and (
            pending := next((s for s in prior.follow_ups if s.pending and not s.dismissed), None)
        ):
            retry = command(prior, "--create", pending.id)
            raise ValueError(
                f"Check the tracker, then reconcile with {retry} "
                f"or set it aside with --dismiss {pending.id}."
            )
        args = ["--base", check.base, *(["--tool", tool] if tool else []), "--", check.task.task_id]
        if not approval.confirm_action(
            describe(check)
            + "\nSend the brief, linked text and visible changes for one read-only comparison?",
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
        check.follow_ups = tuple(
            previous.get(draft)
            or Suggestion(id=gates.digest(check.inputs, draft.model_dump_json())[:12], draft=draft)
            for draft in dict.fromkeys(result.follow_ups)
        )
        _save(check)
        return check


def _content(check: ScopeCheck, item: Suggestion) -> str:
    key = check.task
    token = "WADE-" + item.id
    marker = token if key.provider == ProviderID.CLICKUP else f"<!-- {token} -->"
    return "\n\n".join(
        (
            "## Complexity\n\n" + item.draft.complexity,
            item.draft.body,
            "Follow-up to " + format_task_ref(key.task_id, key.provider),
            marker,
        )
    )


def _publish(evidence: Evidence, check: ScopeCheck, item: Suggestion) -> str:
    root, config = evidence.root, evidence.config.provider
    repo = check.task.scope if check.task.provider == ProviderID.GITHUB else None
    body = _content(check, item)
    draft = item.draft
    if item.pending:
        key = planned_tasks.find_in(root, config, "WADE-" + item.id, repo)
        if not key:
            raise ValueError("Previous creation remains unconfirmed. Inspect the destination.")
    else:
        repository_id = github.issue_repository(repo) if repo else None
        question = (
            f"Create one {draft.complexity} task in {check.destination}?\n"
            f"{draft.title}\n\n{body}\n\nEvidence · {draft.evidence}"
        )
        if not approval.confirm_action(question, command(check, "--create", item.id)):
            item.dismissed = True
            _save(check)
            return "Dismissed. The tracker is unchanged."
        _current(check)
        if repo and github.issue_repository(repo) != repository_id:
            raise ValueError("The destination repository changed. Check the tracker.")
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
    item.pending = False
    item.created = key
    _save(check)
    return f"Verified {key.provider} task {key.task_id} in {check.destination}."


def act(path: Path, identity: str, action: str, *, preview: bool) -> str:
    place = snapshot(path).checkout
    with file_lock(
        place.common_dir / ".wade" / Path(*_FOLDER) / associations.filename(place),
        create_parent=False,
    ):
        check = _load(place)
        item = next((i for i in check.follow_ups if i.id == identity), None) if check else None
        if not check or not item:
            raise ValueError("No matching suggestion on this checkout. Run wade scope-check.")
        if action != "create":
            if item.created or (item.pending and action != "dismiss") or preview:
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
        # Once attempted, the only permitted action is to verify the original write.
        # A new edit must not prevent that readback.
        evidence = _current(check, receipt=item.pending or item.created is not None)
        if item.created:
            return f"Already created task {item.created.task_id}."
        if preview:
            return f"{check.destination} · {item.draft.title}\n{_content(check, item)}"
        try:
            return _publish(evidence, check, item)
        except _ERRORS as exc:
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

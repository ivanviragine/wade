"""Apply one evidence-backed status change. A refresh or hook is never a write trigger."""

from __future__ import annotations

import hashlib
import re
import shlex
import time
from contextlib import closing, suppress
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from wade.config.loader import ConfigError
from wade.config.status import destination, meaning
from wade.git import candidate, delivery_work
from wade.git.checkout import checkout_locations, snapshot
from wade.git.delivery import remote_target
from wade.git.repo import GitError
from wade.models.activity import Exclusions, Registration
from wade.models.config import ProviderID, StatusEvent, Tracker
from wade.models.continuity import TaskKey
from wade.models.daily import TaskFact, Work
from wade.models.preferences import DirectoryItem
from wade.models.recipe import DeliveryTarget, Preview
from wade.models.run import Run, StatusAction
from wade.providers import delivery as github
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import (
    approval,
    associations,
    board_status,
    daily,
    daily_sources,
    daily_views,
    delivery_preview,
    personal,
    repo_groups,
    requirements,
    status_hints,
)
from wade.services.daily_sources import DEFAULT_SECONDS, PROVIDER_ERRORS
from wade.services.delivery import records
from wade.services.personal import PersonalError
from wade.services.project_setup import confirmed_settings, confirmed_tracker, resolve_target
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_RECEIPTS = status_hints.RECEIPTS


class Change(BaseModel):
    model_config = ConfigDict(frozen=True)

    project: Registration
    tracker: Tracker
    rules: Exclusions
    task: TaskFact
    target: str
    evidence: str
    reason: str
    event: StatusEvent | Literal["manual"]
    pr: int | None = None
    run_id: str | None = None
    personal_event: str | None = None


class Receipt(BaseModel):
    key: TaskKey
    current: str
    target: str
    event: StatusEvent | Literal["manual"]
    evidence: str
    run_id: str | None
    personal_event: str | None = None
    confirmed: bool = False


def options(target: DeliveryTarget) -> tuple[tuple[StatusAction, ...], tuple[str, ...]]:
    tracker = target.config.provider
    available = []
    warnings = []
    events: tuple[StatusEvent, ...] = ("ready", "merged", "started", "draft")
    for event in events:
        if event in ("started", "draft") and event not in tracker.status_rules:
            continue
        try:
            status = destination(tracker, event)
        except ValueError as exc:
            warnings.append(str(exc))
        else:
            if status:
                available.append(StatusAction(when=event, status=status))
    return tuple(available), tuple(warnings)


def automatic(target: DeliveryTarget) -> tuple[StatusAction, ...]:
    tracker = target.config.provider
    actions, _ = options(target)
    return tuple(action for action in actions if tracker.rule(action.when).mode == "automatic")


def follow_up(saved: Run, request: Preview) -> tuple[StatusAction, ...]:
    """Offer unspent automatic moves for fresh approval on the same PR."""
    prior = saved.preview
    if (
        request.target.config.provider != prior.target.config.provider
        or request.list_id != prior.list_id
        or request.custom_id != prior.custom_id
    ):
        return ()
    # The checkout already exists. Respect opt-outs and never replay a spent move.
    return tuple(
        action
        for action in automatic(request.target)
        if action.when != "started" and status_hints.pending(saved, action)
    )


def describe(preview: Preview, action: StatusAction) -> str:
    return describe_move(preview.target, action, preview.custom_id or preview.key.task_id)


def describe_move(target: DeliveryTarget, action: StatusAction, task: str | None) -> str:
    """A task that adoption is about to create has no number yet."""
    when = {
        "started": "when the approved checkout is prepared",
        "ready": "when the PR is ready",
        "draft": "when the PR returns to draft",
        "merged": f"after full merge into {target.base} with WADE",
    }[action.when]
    provider = target.config.provider
    board = provider.status_board
    if board and action.when != "merged":
        name = f"issue #{task}" if task else "the new issue"
        where = f"{board.owner} project #{board.number} ({board.field})"
        return f"Move {name} on {where} to {action.status!r} {when}"
    name = f"{provider.name} task {task!r}" if task else "the new task"
    return f"Move {name} to {action.status!r} {when}"


def _project(alias: str) -> Registration:
    if alias != ".":
        return personal.selection(alias)
    _, common = checkout_locations(Path.cwd())
    project = personal.registration(common)
    if not project:
        raise PersonalError("Register this checkout with wade repo add . or select --repo ALIAS.")
    return project


def _read(
    project: Registration,
    tracker: Tracker,
    rules: Exclusions,
    task_id: str,
    *,
    resolve_dependencies: bool = False,
) -> TaskFact:
    place = snapshot(project.root).checkout
    if place.common_dir != project.common_dir:
        raise PersonalError("The registered checkout changed. Inspect the project first.")
    deadline = time.monotonic() + DEFAULT_SECONDS
    task = daily_sources.read_one(
        project,
        tracker,
        place,
        task_id,
        rules,
        deadline,
        resolve_dependencies=resolve_dependencies,
    )
    if not associations.permitted(task, rules):
        raise PersonalError("This task or list is excluded.")
    if tracker.status_board:
        # A board outage disables intermediate moves. Issue reads and closure
        # remain independent and never interpret a missing card as a write.
        with suppress(ValueError, OSError, GitError):
            (task,) = board_status.attach(project.root, tracker.status_board, (task,), deadline)
    return task


def _delivered(run: Run, *, merged: bool, draft: bool = False) -> None:
    """Use the approved destination and exact PR. A task reference alone proves no coverage."""
    candidate.verify_source(run)
    pub = run.publication
    if not run.pr or not pub.confirmed or not pub.delivered or not run.head:
        raise PersonalError("This run has no confirmed PR.")
    pr = github.read(run.pr)
    if (
        pr.node_id != pub.confirmed.node_id
        or pr.key != pub.confirmed.key
        or pr.branch != run.destination_branch
        or pr.head != run.head
        or pr.head != pub.confirmed.head
        or pr.base != run.preview.target.base
        or pr.base != pub.confirmed.base
        or pr.key.repository != run.repository
        or pr.draft != draft
    ):
        raise PersonalError("The published PR changed. Check its destination, head and state.")
    if not merged:
        if pr.state != "OPEN":
            raise PersonalError("This PR is no longer ready for review.")
        return
    if not pub.covers_task or pr.state != "MERGED" or not pr.merged_at or not pr.merge_commit:
        raise PersonalError("A complete, verified merge is required before closing this task.")
    try:
        target = resolve_target(run.root, explicit=pr.base, external=run.preview.target.external)
        tip = target.revision
        present = bool(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", pr.merge_commit)) and (
            delivery_work.ancestor(run.root, pr.merge_commit, tip)
        )
    except (GitError, ConfigError):
        present = False
    if not present:
        raise PersonalError("Cannot confirm the merge on the agreed branch.")
    try:
        task = delivery_preview.read_task(
            run.root,
            run.preview.target.config.provider,
            run.preview.key,
            rules=personal.delivery_rules(run.common, target.config.exclude),
        )
    except ConfigError:
        raise PersonalError("Cannot verify the delivered requirements.") from None
    agreed = run.preview.requirements
    if task.keep_open or delivery_preview.scope_digest(task, agreed) != run.preview.scope_digest:
        raise PersonalError("Check child tasks or changed requirements before closing this task.")
    if agreed:
        # The reviewed PR can itself update a living spec. Verify the delivered text,
        # including a squash, and stop if the base changed it subsequently.
        reviewed = requirements.refresh(
            run.root, target.model_copy(update={"revision": pr.head}), agreed
        )
        landed = requirements.refresh(
            run.root, target.model_copy(update={"revision": pr.merge_commit}), agreed
        )
        if (
            reviewed != landed
            or landed != requirements.refresh(run.root, target, agreed)
            or any(now.gap and now != old for old, now in zip(agreed, reviewed, strict=True))
        ):
            raise PersonalError("Check changed requirements before closing this task.")


def _personal_merge(project: Registration, tracker: Tracker, work: Work, *, auto: bool) -> str:
    """Verify an ordinary PR independently, without inventing a managed delivery."""
    assert work.task
    (row,) = work.local
    (pull,) = work.pulls
    link = associations.read(row.location)
    if (
        not link
        or not link.task
        or link.task.key != work.task.key
        or not link.matches_pr(pull)
        or link.linked_at != row.linked_at
    ):
        raise PersonalError("Cannot verify the original task and PR link.")
    current = github.read(pull.key)
    if (
        current.key != pull.key
        or current.state != "MERGED"
        or current.draft
        or not current.merge_commit
        or current.node_id != pull.node_id
        or current.branch != pull.branch
        or current.head != pull.head
        or current.base != pull.base
        or current.merged_at != pull.merged_at
    ):
        raise PersonalError("The merged PR changed. Check its head and destination.")
    requested: str | None = pull.base
    if auto:
        try:
            setup = confirmed_settings(project.root, project.common_dir)
        except ConfigError:
            setup = None
        if not setup or setup.provider != tracker:
            raise PersonalError("Confirm the current setup before automating a handoff.")
        requested = setup.project.base_branch
    _, base, tip = remote_target(project.root, requested)
    if (
        base != pull.base
        or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", current.merge_commit)
        or not delivery_work.ancestor(project.root, current.merge_commit, tip)
    ):
        raise PersonalError("Cannot confirm the merge on the linked PR's target branch.")
    try:
        task = delivery_preview.read_task(
            project.root, tracker, work.task.key, rules=personal.exclusions(project)
        )
    except ConfigError:
        raise PersonalError("Cannot verify the task requirements.") from None
    if task.keep_open or task.title != work.task.title:
        raise PersonalError("Check blockers, child tasks or changed requirements before closing.")
    return current.merge_commit + delivery_preview.scope_digest(task)


def _proof(work: Work, scope: str = "", *, displayed: bool = False) -> str:
    # Editing a file or finishing a review does not retarget a displayed suggestion.
    # Keep the full snapshot comparison between live checks immediately before a write.
    rows = [
        (
            r.location,
            r.linked_at,
            r.linked_head,
            None if displayed else r.snapshot,
            r.delivery.run_id if displayed and r.delivery else r.delivery,
        )
        for r in work.local
    ]
    pulls = [(p.key, p.node_id, p.head, p.base, p.state, p.merged_at) for p in work.pulls]
    return hashlib.sha256(repr((rows, pulls, scope)).encode()).hexdigest()


def _proposal(
    alias: str,
    task_id: str,
    requested: str | None,
    *,
    hiding: bool = False,
    auto: bool = False,
    expected_work: Work | None = None,
) -> Change | str:
    project = _project(alias)
    tracker = personal.tracker(project)
    if not tracker:
        raise PersonalError("Select a tracker with wade repo add first.")
    rules = personal.exclusions(project)
    task = _read(project, tracker, rules, task_id, resolve_dependencies=True)
    target = meaning(tracker, requested) if requested is not None else "done"
    explicit = requested is not None and any(
        rule.status and rule.status.casefold() == requested.casefold()
        for rule in tracker.status_rules.values()
    )
    if not target and not explicit:
        raise PersonalError("Unknown status. Choose the suggested status from wade today.")
    if (
        tracker.status_board
        and target == "done"
        and requested is not None
        and requested.casefold() != "closed"
    ):
        raise PersonalError(
            "Use task close for a verified issue closure. Board choices never close issues."
        )
    current = task.board_status if tracker.status_board and target != "done" else task.status
    if (
        not auto
        and current is not None
        and (
            (requested is not None and requested.casefold() == current.casefold())
            or (not explicit and target == meaning(tracker, current))
            or (task.closed and target == "done")
        )
    ):
        return f"Already {current}. No change."
    view = daily.collect(project.alias, include_declined=not auto)
    work = next((w for w in view.work if w.task and w.task.key == task.key), None)
    if auto and (not work or work.status_mode != "automatic"):
        return "No automatic move pending for this task. Check wade status for suggestions."
    if (
        not work
        or not work.task
        or work.task.status != task.status
        or work.task.board != task.board
        or work.task.closed != task.closed
        or task.blocked is not False
        or (tracker.name == ProviderID.CLICKUP and not task.list_id)
        or work.task.list_id != task.list_id
        or work.task.custom_id != task.custom_id
        or not work.suggestion
        or not work.status_event
        or work.suggestion_project != project.alias
        or daily_views.transition(task, tracker, work.status_event) != work.suggestion
    ):
        raise PersonalError(
            "No matching verified suggestion. Refresh wade status and check the link."
        )
    if not auto:
        if requested is not None and (explicit or tracker.rule(work.status_event).status):
            matches = requested.casefold() == work.suggestion.casefold()
        else:
            matches = meaning(tracker, work.suggestion) == target
        if not matches:
            raise PersonalError(
                "No matching verified suggestion. Refresh wade status and check the link."
            )
    if expected_work and (
        not expected_work.task
        or expected_work.task.key != task.key
        or expected_work.task.status != task.status
        or expected_work.task.board != task.board
        or expected_work.task.list_id != task.list_id
        or expected_work.suggestion != work.suggestion
        or expected_work.status_event != work.status_event
        or expected_work.status_mode != work.status_mode
        or _proof(expected_work, displayed=True) != _proof(work, displayed=True)
    ):
        raise PersonalError("The task, PR or suggestion changed. Refresh the cockpit.")
    reason = work.status_reason or "verified work in the linked checkout"
    if work.pulls:
        pull = work.pulls[0]
        reason = f"{pull.url} is {pull.state} for {pull.base}"
    scope = ""
    managed = [r.delivery for r in work.local if r.delivery]
    run_id = None
    if not hiding and (work.status_event == "merged" or (auto and managed)):
        if len(work.pulls) != 1 or len(managed) > 1 or (not managed and len(work.local) != 1):
            raise PersonalError("Cannot verify one complete delivery.")
        if managed:
            run = records.load(project.common_dir, managed[0].run_id)
            if run.preview.key != task.key or run.pr != work.pulls[0].key:
                raise PersonalError("The delivery link changed.")
            if auto:
                action = StatusAction(when=work.status_event, status=work.suggestion)
                if (
                    run.phase != "published"
                    or not status_hints.pending(run, action)
                    or tracker != run.preview.target.config.provider
                    or (run.trusted and tracker != run.trusted.config.provider)
                    or task.list_id != run.preview.list_id
                    or task.custom_id != run.preview.custom_id
                ):
                    raise PersonalError("The tracker or the approved status action changed.")
                run_id = run.id
            _delivered(
                run, merged=work.status_event == "merged", draft=work.status_event == "draft"
            )
        else:
            scope = _personal_merge(project, tracker, work, auto=auto)
            if not auto:
                reason += ". Confirm only if this PR completes the entire task"
    return Change(
        project=project,
        tracker=tracker,
        rules=rules,
        task=task,
        target=work.suggestion,
        event=work.status_event,
        run_id=run_id,
        personal_event=status_hints.personal_event(work) if auto and not run_id else None,
        pr=work.pr_number,
        reason=reason,
        evidence=_proof(work, scope),
    )


def lock_path(key: TaskKey) -> Path:
    """Share one write lock across updates and status moves for the same task."""
    digest = hashlib.sha256(key.model_dump_json().encode()).hexdigest()
    return Path.home() / ".wade" / Path(*_RECEIPTS) / digest


def _save(receipt: Receipt) -> None:
    name = lock_path(receipt.key).name + ".json"
    if owner := receipt.run_id or receipt.personal_event:
        # Once per named transition, including across a crash or a manual reversal.
        name = status_hints.action_file(owner, receipt.event, receipt.target)
        if not receipt.confirmed:
            if not safe_state.exclusive_write_state_file(
                Path.home(), _RECEIPTS, name, receipt.model_dump_json()
            ):
                raise PersonalError("Cannot reserve another write for this action.")
            return
    if not safe_state.atomic_write_state_file(
        Path.home(), _RECEIPTS, name, receipt.model_dump_json().encode()
    ):
        raise PersonalError("Could not save the status update. Check the tracker before retrying.")


def _intermediate(tracker: Tracker, item: DirectoryItem) -> bool:
    return (item.type or "").casefold() in ("open", "custom", "active") and meaning(
        tracker, item.name
    ) != "done"


def _manual_scope(alias: str) -> tuple[Registration, Tracker, Exclusions]:
    project = _project(alias)
    tracker = personal.tracker(project)
    if not tracker or (tracker.name != ProviderID.CLICKUP and not tracker.status_board):
        raise PersonalError("Choose a registered ClickUp list or GitHub status board.")
    rules = personal.exclusions(project)
    if tracker.status_board:
        return project, tracker, rules
    if tracker.settings["list_id"] in rules.lists:
        raise PersonalError("This list is excluded.")
    if not project.provider and tracker.api_token_env not in (None, "CLICKUP_API_TOKEN"):
        with suppress(ConfigError):
            if confirmed_tracker(project.root, project.common_dir) == tracker:
                return project, tracker, rules
        raise PersonalError("Confirm the custom ClickUp connection with wade init first.")
    return project, tracker, rules


def choices(alias: str) -> tuple[str, ...]:
    """Offer only native, non-completing choices on the registered list or board."""
    project, tracker, _ = _manual_scope(alias)
    if tracker.status_board:
        options = board_status.discover(project.root, tracker.status_board)
        return tuple(row.name for row in options.items if meaning(tracker, row.name) != "done")
    return tuple(
        row.name for row in daily_sources.list_statuses(tracker) if _intermediate(tracker, row)
    )


def _manual(alias: str, task_id: str, status: str) -> Change | str:
    project, tracker, rules = _manual_scope(alias)
    task = _read(project, tracker, rules, task_id, resolve_dependencies=True)
    if task.closed or (not tracker.status_board and meaning(tracker, task.status) == "done"):
        raise PersonalError("Choose an open task.")
    if tracker.status_board:
        if not task.board or not task.board.writable:
            raise PersonalError(
                "Check the issue card, board field and GitHub project write access."
            )
    elif task.list_id != tracker.settings["list_id"]:
        raise PersonalError("Choose an open task on the configured list.")
    if task.selected_status and task.selected_status.casefold() == status.casefold():
        return f"Already {task.selected_status}. No change."
    if task.blocked is not False and meaning(tracker, status) != "blocked":
        raise PersonalError("Check unresolved prerequisites before moving this task.")
    return Change(
        project=project,
        tracker=tracker,
        rules=rules,
        task=task,
        target=status,
        evidence="manual",
        reason="Direct status request",
        event="manual",
    )


def move(
    alias: str, task_id: str, status: str, *, apply: bool = False, expected: TaskFact | None = None
) -> str:
    """Intentional one-off correction. No PR or branch claim, and no completion."""
    before = _manual(alias, task_id, status)
    if isinstance(before, str):
        return before
    task = before.task
    if expected and (
        expected.key != task.key
        or expected.status != task.status
        or expected.list_id != task.list_id
        or expected.board != task.board
    ):
        raise PersonalError("The task or status changed. Refresh before moving it.")
    board = before.tracker.status_board
    scope = (
        f"{board.owner} project #{board.number} ({board.field})"
        if board
        else f"list {task.list_id!r}"
    )
    question = (
        f"Move {daily_views.task_name(task)!r} ({task.title!r}) on {scope} "
        f"from {task.selected_status or 'no selection'!r} to {status!r}?"
    )
    reference = alias if repo_groups.is_repository_reference(alias) else before.project.alias
    command = shlex.join(["wade", "task", "move", "--repo", reference, "--", task_id, status])
    if not apply:
        _check_destination(before, automatic=False)
        if not approval.confirm_action(question, command):
            return "Kept the current status."
    observed = _commit(before, reference, task_id, status)
    return observed if isinstance(observed, str) else _verified(observed)


def _check_destination(change: Change, *, automatic: bool) -> None:
    """Validate project rules against the actual list immediately before a write."""
    tracker = change.tracker
    if tracker.status_board and change.event != "merged":
        card = change.task.board
        if (
            not card
            or not card.writable
            or not card.option(change.target)
            or meaning(tracker, change.target) == "done"
        ):
            raise PersonalError("Select an open status on an existing writable issue card.")
        return
    if tracker.name != ProviderID.CLICKUP or (
        not tracker.status_rules and change.event != "manual"
    ):
        return
    if change.task.list_id != tracker.settings["list_id"]:
        raise PersonalError("The task is outside the list configured for these status rules.")
    matching = [
        row
        for row in daily_sources.list_statuses(tracker)
        if row.name.casefold() == change.target.casefold()
    ]
    if len(matching) != 1 or not matching[0].type:
        raise PersonalError(
            "Cannot verify the destination on this ClickUp list. Check the status rules."
        )
    if (change.event != "merged" or automatic) and not _intermediate(tracker, matching[0]):
        raise PersonalError(
            "A completion status needs a verified merge and approval for the full task."
        )


def _verified(task: TaskFact) -> str:
    return f"Verified {daily_views.task_name(task)} · {task.current_status}."


def _apply(change: Change, *, run_id: str | None = None, auto: bool = False) -> TaskFact:
    task, project, tracker = change.task, change.project, change.tracker
    key = task.key
    _check_destination(change, automatic=auto)
    board = tracker.status_board if change.event != "merged" else None
    receipt = Receipt(
        key=key,
        current=task.current_status,
        target=change.target,
        evidence=change.evidence,
        run_id=run_id,
        event=change.event,
        personal_event=change.personal_event,
    )
    _save(receipt)
    # Always inspect the result, even when the provider lost the response.
    with suppress(*PROVIDER_ERRORS):
        if board:
            board_status.update(project.root, board, task, change.target)
        elif key.provider == ProviderID.CLICKUP:
            with closing(ClickUpProvider(tracker)) as client:
                client.move(key.task_id, change.target)
        elif key.provider == ProviderID.GITHUB:
            GitHubProvider(tracker).close_issue(key.scope, key.task_id)
        else:
            MarkdownIssueProvider(tracker, project_root=project.root).close_task(key.task_id)
    try:
        observed = _read(project, tracker, change.rules, key.task_id)
    except (ValueError, GitError, OSError):
        raise PersonalError(
            "Status update unconfirmed. Refresh the tracker before retrying."
        ) from None
    if (
        observed.key != key
        or task.list_id != observed.list_id
        or (board and not board_status.verified(task, observed, change.target))
        or (not board and observed.status.casefold() != change.target.casefold())
    ):
        raise PersonalError("The tracker did not confirm this change. Refresh wade status.")
    receipt.confirmed = True
    _save(receipt)
    with suppress(ValueError, OSError):
        status_hints.observe(project.common_dir, observed, tracker, None, pr=change.pr)
    return observed


def _commit(
    before: Change, alias: str, task_id: str, requested: str | None, *, auto: bool = False
) -> TaskFact | str:
    task = before.task
    with file_lock(lock_path(task.key), create_parent=False):
        if before.event == "manual":
            after = _manual(alias, task_id, before.target)
        else:
            after = _proposal(alias, task_id, requested, auto=auto)
        if isinstance(after, str):
            return after
        if after != before.model_copy(
            update={"task": task.model_copy(update={"observed_at": after.task.observed_at})}
        ):
            raise PersonalError("The task, link or evidence changed. Review wade status again.")
        if repo_groups.is_repository_reference(alias) and _project(alias) != before.project:
            raise PersonalError("The repository changed. Review wade status again.")
        return _apply(after, run_id=after.run_id, auto=auto and not after.run_id)


def sync(
    alias: str, task_id: str, *, pr: int | None = None, expected_work: Work | None = None
) -> str:
    """Apply one already approved automatic rule. Never override a hidden suggestion."""
    before = _proposal(alias, task_id, None, auto=True, expected_work=expected_work)
    if isinstance(before, str):
        return before
    if before.pr is not None and pr is None:
        raise PersonalError(f"Check the linked PR and include --pr {before.pr} to sync this move.")
    if pr != before.pr:
        raise PersonalError("The move now refers to a different PR. Refresh wade status.")
    reference = alias if repo_groups.is_repository_reference(alias) else before.project.alias
    observed = _commit(before, reference, task_id, None, auto=True)
    return observed if isinstance(observed, str) else _verified(observed)


def start(path: Path, task_id: str) -> Work:
    """Starting a link can apply its own rule, never an unrelated PR event."""
    work = daily.start(path, task_id)
    if work.status_event != "started" or work.status_mode != "automatic":
        return work
    assert work.task and work.suggestion_project
    try:
        before = _proposal(work.suggestion_project, task_id, None, auto=True)
        if isinstance(before, str):
            work.status_result = before
            return work
        if (
            before.event != "started"
            or before.task.key != work.task.key
            or before.target != work.suggestion
            or before.evidence != _proof(work)
        ):
            raise PersonalError("The linked work changed. Review wade status.")
        observed = _commit(before, work.suggestion_project, task_id, None, auto=True)
        if isinstance(observed, str):
            work.status_result = observed
            return work
        work.task = observed
        work.suggestion = work.suggestion_project = work.command = None
        work.status_result = _verified(observed)
    except (ValueError, GitError, OSError) as exc:
        work.status_result = f"Check the optional status move. {exc}"
    return work


def update(
    alias: str,
    task_id: str,
    requested: str | None,
    *,
    snooze: bool = False,
    apply: bool = False,
    dismiss: bool = False,
    expected: TaskKey | None = None,
    expected_pr: int | None = None,
    expected_work: Work | None = None,
) -> str:
    """Standalone status actions never inherit a run's permission."""
    if sum((snooze, apply, dismiss)) > 1:
        raise PersonalError("Choose one of --apply, --dismiss or --snooze.")
    before = _proposal(
        alias, task_id, requested, hiding=snooze or dismiss, expected_work=expected_work
    )
    if isinstance(before, str):
        return before
    task, project = before.task, before.project
    if expected and task.key != expected:
        raise PersonalError("Tracker or task changed. Refresh before updating.")
    if expected_pr is not None and before.pr != expected_pr:
        raise PersonalError("The suggestion now refers to a different PR. Refresh wade status.")
    if snooze:
        status_hints.snooze(project.common_dir, task, before.target, before.pr)
        return "Snoozed this status suggestion for one day. The tracker is unchanged."
    board = before.tracker.status_board if before.event != "merged" else None
    scope = f"on {board.owner} project #{board.number} ({board.field}) " if board else ""
    question = (
        f"{before.reason}. Move {task.key.provider} {task.key.scope!r} task "
        f"{daily_views.task_name(task)!r} ({task.title!r}) {scope}"
        f"from {(task.selected_status or 'no selection') if board else task.status!r} "
        f"to {before.target!r}?"
    )
    reference = alias if repo_groups.is_repository_reference(alias) else project.alias
    command = daily_views.command(reference, task, before.target, before.pr)
    try:
        # Status alone can be confirmed conversationally. Never extend this
        # exception to task content, publication, merge or launch approval.
        approved = apply or (not dismiss and approval.confirm_action(question, command))
    except approval.NeedsTerminalError as exc:
        raise approval.NeedsTerminalError(f"{question} {exc}") from None
    if not approved:
        status_hints.decline(project.common_dir, task, before.target, before.pr)
        return "Kept the current status. The suggestion is dismissed until the situation changes."
    observed = _commit(before, reference, task_id, requested)
    return observed if isinstance(observed, str) else _verified(observed)


def preapproved(run: Run, when: StatusEvent) -> str:
    """Optional delivery-side action. A status problem cannot roll back a PR."""
    action = next((a for a in run.status_actions if a.when == when), None)
    if not action:
        return ""
    try:
        key = run.preview.key
        with file_lock(lock_path(key), create_parent=False):
            available, _ = options(run.preview.target)
            if action not in available or not status_hints.pending(run, action):
                raise PersonalError("The requested action changed.")
            tracker = run.preview.target.config.provider
            if run.trusted and tracker != run.trusted.config.provider:
                raise PersonalError("The tracker changed.")
            project = personal.registration(run.common) or Registration(
                alias="delivery", root=run.root, common_dir=run.common
            )
            rules = personal.exclusions(project)
            state = candidate.inspect(run)
            if (
                project.root != run.root
                or not personal.observes(state.checkout, rules)
                or state.changes
                or state.checkout.head != (run.start if when == "started" else run.head)
            ):
                raise PersonalError("The checkout changed or is excluded.")
            link = associations.current(state.checkout)
            if link and ((link.task and link.task.key != key) or (link.pr and link.pr != run.pr)):
                raise PersonalError("Delivery conflicts with a personal link.")
            if when != "started":
                _delivered(run, merged=when == "merged", draft=when == "draft")
            elif not run.prepared or run.phase != "preparing":
                raise PersonalError("This launch has already advanced.")
            task = _read(project, tracker, rules, key.task_id, resolve_dependencies=True)
            target = daily_views.transition(task, tracker, when)
            if (
                task.key != key
                or target != action.status
                or (
                    key.provider == ProviderID.CLICKUP
                    and (
                        not run.preview.list_id
                        or task.list_id != run.preview.list_id
                        or task.custom_id != run.preview.custom_id
                    )
                )
            ):
                return " No tracker change needed or eligible."
            if not approval.confirm_action(
                f"Move {key.provider} {key.scope!r} task {daily_views.task_name(task)!r} "
                f"({task.title!r}) "
                f"from {task.current_status!r} to {target!r}?",
                daily_views.command(project.alias, task, target, run.pr.number if run.pr else None),
            ):
                return " Kept the current task status."
            current = _read(project, tracker, rules, key.task_id, resolve_dependencies=True)
            if current != task.model_copy(update={"observed_at": current.observed_at}):
                raise PersonalError("The tracker changed during confirmation.")
            if when != "started":
                _delivered(run, merged=when == "merged", draft=when == "draft")
            observed = _apply(
                Change(
                    project=project,
                    tracker=tracker,
                    rules=rules,
                    task=task,
                    target=target,
                    event=when,
                    reason=when,
                    pr=run.pr.number if run.pr else None,
                    evidence=run.head or run.start,
                ),
                run_id=run.id,
            )
            return " " + _verified(observed)
    except (ValueError, OSError, GitError):
        if when == "started":
            return " The task is linked. Check the optional status change with wade status."
        return " Check the optional status change with wade status. The PR is preserved."

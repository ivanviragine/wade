"""Apply one evidence-backed status change. A refresh or hook is never a write trigger."""

from __future__ import annotations

import hashlib
import re
import time
from contextlib import closing, suppress
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from wade.config.loader import ConfigError
from wade.git import candidate, delivery_work
from wade.git.checkout import checkout_locations, snapshot
from wade.git.repo import GitError
from wade.models.activity import Exclusions, Registration
from wade.models.config import ProviderID, Tracker
from wade.models.continuity import TaskKey
from wade.models.daily import TaskFact, Work
from wade.models.recipe import Preview
from wade.models.run import Run, StatusAction
from wade.providers import delivery as github
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.providers.markdown import MarkdownIssueProvider
from wade.services import (
    approval,
    associations,
    daily,
    daily_sources,
    daily_views,
    delivery_preview,
    personal,
    requirements,
    status_hints,
)
from wade.services.daily_sources import DEFAULT_SECONDS, PROVIDER_ERRORS
from wade.services.delivery import records
from wade.services.project_setup import resolve_target
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_RECEIPTS = ("status", "writes")


class Change(BaseModel):
    model_config = ConfigDict(frozen=True)

    project: Registration
    tracker: Tracker
    rules: Exclusions
    task: TaskFact
    target: str
    evidence: str
    reason: str


class Receipt(BaseModel):
    key: TaskKey
    current: str
    target: str
    evidence: str
    run_id: str | None
    confirmed: bool = False


def options(preview: Preview) -> tuple[tuple[StatusAction, ...], tuple[str, ...]]:
    tracker = preview.target.config.provider
    names = daily_views.status_names(tracker)
    actions = []
    if "in_review" in names:
        actions.append(StatusAction(when="ready", status=names["in_review"][0]))
    actions.append(StatusAction(when="merged", status=names["done"][0]))
    available = []
    warnings = []
    for action in actions:
        try:
            daily_views.meaning(tracker, action.status)
        except ValueError as exc:
            warnings.append(str(exc))
        else:
            available.append(action)
    return tuple(available), tuple(warnings)


def describe(preview: Preview, action: StatusAction) -> str:
    when = (
        "when the PR is ready"
        if action.when == "ready"
        else (f"after full merge into {preview.target.base} with WADE")
    )
    label = preview.custom_id or preview.key.task_id
    return f"Move {preview.key.provider} task {label!r} to {action.status!r} {when}"


def _project(alias: str) -> Registration:
    if alias != ".":
        return personal.by_alias(alias)
    _, common = checkout_locations(Path.cwd())
    project = personal.registration(common)
    if not project:
        raise ValueError("Register this checkout with wade repo add . or select --repo ALIAS.")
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
        raise ValueError("The registered checkout changed. Inspect the project first.")
    task = daily_sources.read_one(
        project,
        tracker,
        place,
        task_id,
        rules,
        time.monotonic() + DEFAULT_SECONDS,
        resolve_dependencies=resolve_dependencies,
    )
    if not associations.permitted(task, rules):
        raise ValueError("This task or list is excluded.")
    return task


def _delivered(run: Run, *, merged: bool) -> None:
    """Use the approved destination and exact PR. A task reference alone proves no coverage."""
    candidate.verify_source(run)
    pub = run.publication
    if not run.pr or not pub.confirmed or not pub.delivered or not run.head:
        raise ValueError("This run has no confirmed PR.")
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
        or pr.draft
    ):
        raise ValueError("The published PR changed. Check its destination, head and state.")
    if not merged:
        if pr.state != "OPEN":
            raise ValueError("This PR is no longer ready for review.")
        return
    if not pub.covers_task or pr.state != "MERGED" or not pr.merged_at or not pr.merge_commit:
        raise ValueError("A complete, verified merge is required before closing this task.")
    try:
        target = resolve_target(run.root, explicit=pr.base)
        tip = target.revision
        present = bool(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", pr.merge_commit)) and (
            delivery_work.ancestor(run.root, pr.merge_commit, tip)
        )
    except (GitError, ConfigError):
        present = False
    if not present:
        raise ValueError("Cannot confirm the merge on the agreed branch.")
    try:
        task = delivery_preview.read_task(
            run.root,
            run.preview.target.config.provider,
            run.preview.key,
            rules=personal.delivery_rules(run.common, target.config.exclude),
        )
    except ConfigError:
        raise ValueError("Cannot verify the delivered requirements.") from None
    agreed = run.preview.requirements
    if task.keep_open or delivery_preview.scope_digest(task, agreed) != run.preview.scope_digest:
        raise ValueError("Check child tasks or changed requirements before closing this task.")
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
            raise ValueError("Check changed requirements before closing this task.")


def _proof(work: Work) -> str:
    # Ignore changing observation times, CI and unrelated review activity.
    rows = [(r.location, r.linked_at, r.linked_head, r.snapshot, r.delivery) for r in work.local]
    pulls = [(p.key, p.head, p.base, p.state, p.merged_at) for p in work.pulls]
    return hashlib.sha256(repr((rows, pulls)).encode()).hexdigest()


def _proposal(alias: str, task_id: str, requested: str | None) -> Change | str:
    project = _project(alias)
    tracker = personal.tracker(project)
    if not tracker:
        raise ValueError("Select a tracker with wade repo add first.")
    rules = personal.exclusions(project)
    task = _read(project, tracker, rules, task_id, resolve_dependencies=True)
    target = daily_views.meaning(tracker, requested) if requested is not None else "done"
    if not target:
        raise ValueError("Unknown status. Choose the suggested status from wade today.")
    if target == daily_views.meaning(tracker, task.status) or (task.closed and target == "done"):
        return f"Already {task.status}. No change."
    view = daily.collect(project.alias, include_declined=True)
    work = next((w for w in view.work if w.task and w.task.key == task.key), None)
    if (
        not work
        or not work.task
        or work.task.status != task.status
        or work.task.closed != task.closed
        or task.blocked is not False
        or (tracker.name == ProviderID.CLICKUP and not task.list_id)
        or work.task.list_id != task.list_id
        or work.task.custom_id != task.custom_id
        or not work.suggestion
        or daily_views.meaning(tracker, work.suggestion) != target
    ):
        raise ValueError("No matching verified suggestion. Refresh wade status and check the link.")
    reason = "verified work in the linked checkout"
    if work.pulls:
        pull = work.pulls[0]
        reason = f"{pull.url} is {pull.state} for {pull.base}"
    if target == "done":
        managed = [r.delivery for r in work.local if r.delivery]
        if len(managed) != 1:
            raise ValueError("Cannot verify one complete delivery.")
        run = records.load(project.common_dir, managed[0].run_id)
        if run.preview.key != task.key or run.pr != work.pulls[0].key:
            raise ValueError("The delivery link changed.")
        _delivered(run, merged=True)
    return Change(
        project=project,
        tracker=tracker,
        rules=rules,
        task=task,
        target=work.suggestion,
        reason=reason,
        evidence=_proof(work),
    )


def lock_path(key: TaskKey) -> Path:
    """Share one write lock across updates and status moves for the same task."""
    digest = hashlib.sha256(key.model_dump_json().encode()).hexdigest()
    return Path.home() / ".wade" / Path(*_RECEIPTS) / digest


def _save(receipt: Receipt) -> None:
    name = lock_path(receipt.key).name + ".json"
    if receipt.run_id:
        # Once per named transition, including across a crash or a manual reversal.
        digest = hashlib.sha256(receipt.target.encode()).hexdigest()
        name = receipt.run_id + "-" + digest + ".json"
        if not receipt.confirmed:
            if not safe_state.exclusive_write_state_file(
                Path.home(), _RECEIPTS, name, receipt.model_dump_json()
            ):
                raise ValueError("Cannot reserve another write for this action.")
            return
    if not safe_state.atomic_write_state_file(
        Path.home(), _RECEIPTS, name, receipt.model_dump_json().encode()
    ):
        raise ValueError("Could not save the status update. Check the tracker before retrying.")


def _apply(change: Change, *, run_id: str | None = None) -> str:
    task, project, tracker = change.task, change.project, change.tracker
    key = task.key
    receipt = Receipt(
        key=key, current=task.status, target=change.target, evidence=change.evidence, run_id=run_id
    )
    _save(receipt)
    # Always inspect the result, even when the provider lost the response.
    with suppress(*PROVIDER_ERRORS):
        if key.provider == ProviderID.CLICKUP:
            with closing(ClickUpProvider(tracker)) as client:
                client.move(key.task_id, change.target)
        elif key.provider == ProviderID.GITHUB:
            GitHubProvider(tracker).close_issue(key.scope, key.task_id)
        else:
            MarkdownIssueProvider(tracker, project_root=project.root).close_task(key.task_id)
    try:
        observed = _read(project, tracker, change.rules, key.task_id)
    except (ValueError, GitError, OSError):
        raise ValueError(
            "Status update unconfirmed. Refresh the tracker before retrying."
        ) from None
    if (
        observed.key != key
        or task.list_id != observed.list_id
        or observed.status.casefold() != change.target.casefold()
    ):
        raise ValueError("The tracker did not confirm this change. Refresh wade status.")
    receipt.confirmed = True
    _save(receipt)
    with suppress(ValueError, OSError):
        status_hints.observe(project.common_dir, observed, tracker, None)
    return f"Verified {daily_views.task_name(observed)} · {observed.status}."


def update(
    alias: str,
    task_id: str,
    requested: str | None,
    *,
    snooze: bool = False,
    expected: TaskKey | None = None,
) -> str:
    """Standalone status actions never inherit a run's permission."""
    before = _proposal(alias, task_id, requested)
    if isinstance(before, str):
        return before
    task, project = before.task, before.project
    if expected and task.key != expected:
        raise ValueError("Tracker or task changed. Refresh before updating.")
    if snooze:
        status_hints.snooze(project.common_dir, task, before.target)
        return "Snoozed this status suggestion for one day. The tracker is unchanged."
    question = (
        f"{before.reason}. Move {task.key.provider} {task.key.scope!r} task "
        f"{daily_views.task_name(task)!r} ({task.title!r}) "
        f"from {task.status!r} to {before.target!r}?"
    )
    command = daily_views.command(project.alias, task, before.target)
    try:
        approved = approval.confirm_action(question, command)
    except approval.NeedsTerminalError as exc:
        raise approval.NeedsTerminalError(f"{question} {exc}") from None
    if not approved:
        status_hints.decline(project.common_dir, task, before.target)
        return "Kept the current status. The suggestion is dismissed until the situation changes."
    with file_lock(lock_path(task.key), create_parent=False):
        after = _proposal(alias, task_id, requested)
        if isinstance(after, str):
            return after
        if after != before.model_copy(
            update={"task": task.model_copy(update={"observed_at": after.task.observed_at})}
        ):
            raise ValueError("The task, link or evidence changed. Review wade status again.")
        return _apply(after)


def preapproved(run: Run, when: Literal["ready", "merged"]) -> str:
    """Optional delivery-side action. A status problem cannot roll back a PR."""
    action = next((a for a in run.status_actions if a.when == when), None)
    if not action:
        return ""
    try:
        key = run.preview.key
        with file_lock(lock_path(key), create_parent=False):
            available, _ = options(run.preview)
            if action not in available or not any(
                a.action == "launch" and action in a.status_actions for a in run.approvals
            ):
                raise ValueError("The requested action changed.")
            tracker = run.preview.target.config.provider
            if run.trusted and tracker != run.trusted.config.provider:
                raise ValueError("The tracker changed.")
            project = personal.registration(run.common) or Registration(
                alias="delivery", root=run.root, common_dir=run.common
            )
            rules = personal.exclusions(project)
            state = candidate.inspect(run)
            if (
                project.root != run.root
                or not personal.observes(state.checkout, rules)
                or state.changes
                or state.checkout.head != run.head
            ):
                raise ValueError("The checkout changed or is excluded.")
            link = associations.current(state.checkout)
            if link and ((link.task and link.task.key != key) or (link.pr and link.pr != run.pr)):
                raise ValueError("Delivery conflicts with a personal link.")
            _delivered(run, merged=when == "merged")
            task = _read(project, tracker, rules, key.task_id, resolve_dependencies=True)
            target = daily_views.transition(
                task, tracker, "done" if when == "merged" else "in_review"
            )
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
            return " " + _apply(
                Change(
                    project=project,
                    tracker=tracker,
                    rules=rules,
                    task=task,
                    target=target,
                    reason=when,
                    evidence=run.head or "",
                ),
                run_id=run.id,
            )
    except (ValueError, OSError, GitError):
        return " Check the optional status change with wade status. The PR is preserved."

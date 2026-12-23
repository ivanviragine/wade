"""Resolve only actions offered on a row. Keep launches in the foreground terminal."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path

from wade.git.checkout import checkout_locations
from wade.models.cockpit import Click, Control, Operation, Outcome, Overview
from wade.models.cockpit_settings import StatusRequest
from wade.models.config import ProviderID
from wade.models.continuity import WorkLinks
from wade.models.daily import LocalWork, Work
from wade.models.recipe import Preview
from wade.models.run import Run
from wade.services import (
    associations,
    continuity,
    daily_sources,
    daily_views,
    delivery_preview,
    personal,
    task_status,
)
from wade.services.delivery import controller, flow, records, terminal

_CHANGED = "Work changed. Refresh the cockpit before continuing."


def _links(work: Work, row: LocalWork) -> WorkLinks:
    if row.delivery:
        return WorkLinks(task=work.task.key if work.task else None, pr=row.delivery.pr)
    assert row.checkpoint
    return row.checkpoint.links


def controls(work: Work, *, offline: bool) -> tuple[Control, ...]:
    choices = []
    for index, row in enumerate(work.local):
        project = row.project
        if row.delivery:
            if row.delivery.terminal:
                choices.append(
                    Control(
                        project=project,
                        row=index,
                        kind="terminal",
                        label="Open terminal",
                        # A read-only attachment stays valid across tab refreshes
                        # only for this launch. Mutations still get fresh IDs.
                        id=row.delivery.terminal,
                    )
                )
                if row.delivery.phase != "decision":
                    continue
            if offline:
                continue
        if row.delivery or row.checkpoint:
            links = _links(work, row)
            task, pr = links.task, links.pr
            if task:
                name = (
                    daily_views.task_name(work.task)
                    if work.task and work.task.key == task
                    else task.task_id
                )
                choices.append(
                    Control(project=project, row=index, kind="task", label=f"Resume {name}")
                )
            if pr:
                choices.append(
                    Control(project=project, row=index, kind="pr", label=f"Resume PR #{pr.number}")
                )
            if not task and not pr:
                choices.append(
                    Control(project=project, row=index, kind="resume", label="Resume checkout")
                )
        if (
            not offline
            and not work.task
            and not work.uncertain
            and not row.delivery
            and row.snapshot
            and row.location.branch
        ):
            choices.append(Control(project=project, row=index, kind="link", label="Link task"))

    if work.task and not offline and not work.uncertain:
        if (
            not work.task.closed
            and len(work.projects) == 1
            and (
                work.task.key.provider == ProviderID.CLICKUP
                or (work.task.board and work.task.board.writable)
            )
        ):
            choices.append(Control(project=work.project, kind="move", label="Change status"))
        if work.suggestion and work.suggestion_project:
            choices.append(
                Control(
                    project=work.suggestion_project,
                    kind="status",
                    label=f"Move to {work.suggestion}",
                )
            )
        if (
            not work.task.closed
            and not work.task.blocked
            and not any(row.delivery for row in work.local)
        ):
            for alias in work.projects:
                label = "Start task" if len(work.projects) == 1 else f"Start in {alias}"
                choices.append(Control(project=alias, kind="start", label=label))
    return tuple(choices)


def select(view: Overview, click: Click) -> Operation:
    for card in view.cards:
        for choice in card.controls:
            if choice.id == click.id:
                if (choice.kind == "link") != (click.task_id is not None):
                    raise ValueError("Only a new link accepts a task ID.")
                return Operation(control=choice, work=card.work, task_id=click.task_id)
    raise ValueError(_CHANGED)


def status(view: Overview, request: StatusRequest) -> Outcome:
    """One explicit status click, bound to a server-issued control in this view."""
    op = select(view, Click(id=request.id))
    action = request.action
    direct = action in ("move", "choices")
    if (
        view.offline
        or op.control.kind != ("move" if direct else "status")
        or (action == "move") != (request.status is not None)
    ):
        raise ValueError(_CHANGED)
    _root(op)
    task, alias = op.work.task, op.control.project
    assert task
    if action == "choices":
        return Outcome(message="Open statuses", options=task_status.choices(alias))
    number = task.key.task_id
    if action == "move":
        assert request.status
        message = task_status.move(alias, number, request.status, apply=True, expected=task)
    elif action == "apply" and op.work.status_mode == "automatic":
        message = task_status.sync(alias, number, pr=op.work.pr_number, expected_work=op.work)
    else:
        assert op.work.suggestion
        message = task_status.update(
            alias,
            number,
            op.work.suggestion,
            expected=task.key,
            expected_pr=op.work.pr_number,
            apply=action == "apply",
            snooze=action == "snooze",
            dismiss=action == "dismiss",
            expected_work=op.work,
        )
    return Outcome(message=message, refresh=True)


def _local(op: Operation) -> LocalWork:
    assert op.control.row is not None
    return op.work.local[op.control.row]


def _root(op: Operation) -> Path:
    project = personal.by_alias(op.control.project)
    if project != op.work.registrations.get(project.alias) or checkout_locations(project.root) != (
        project.root,
        project.common_dir,
    ):
        raise ValueError(_CHANGED)
    rules = personal.exclusions(project)
    if op.work.task and not associations.permitted(op.work.task, rules):
        raise ValueError(_CHANGED)
    if op.control.row is not None:
        location = _local(op).location
        if location.common_dir != project.common_dir or not personal.observes(location, rules):
            raise ValueError(_CHANGED)
    return project.root


def _selectors(op: Operation) -> tuple[str | None, int | None]:
    links = _links(op.work, _local(op))
    key, pr = links.task, links.pr
    if op.control.kind == "task":
        if not key:
            raise ValueError(_CHANGED)
        return key.task_id, None
    if op.control.kind == "pr":
        if not pr:
            raise ValueError(_CHANGED)
        return None, pr.number
    return None, None


def _managed(op: Operation, root: Path) -> Run:
    row = _local(op)
    assert row.delivery
    run: Run | None
    if op.control.kind == "terminal":
        run = records.load(row.location.common_dir, row.delivery.run_id)
    else:
        key, pr = _selectors(op)
        run = controller.select(root, task_id=key, pr=pr, branch=row.location.branch)
    if (
        not run
        or run.id != row.delivery.run_id
        or run.root != root
        or run.checkout != row.location.path
        or run.branch != row.location.branch
        or (op.work.task and run.preview.key != op.work.task.key)
        or not associations.permitted(
            run.preview, personal.exclusions(personal.by_alias(row.project))
        )
    ):
        raise ValueError(_CHANGED)
    return run


def local_action(op: Operation) -> Outcome | None:
    """Link, recover or attach without launching another writer."""
    if op.control.kind == "terminal":
        run = _managed(op, _root(op))
        address = terminal.resolve(run, op.control.id)
        return Outcome(
            message="Terminal connected." if address else "This terminal is no longer available.",
            terminal_url=address,
        )
    if op.control.row is None or _local(op).delivery:
        return None
    root = _root(op)
    row = _local(op)
    if op.control.kind == "link":
        assert row.snapshot and op.task_id
        after = daily_sources.link(row.location.path, op.task_id, unlinked=row.snapshot.checkout)
        assert after.task
        return Outcome(
            message=f"Linked to {daily_views.task_name(after.task)}. Refresh to see the task."
        )
    saved = row.checkpoint
    assert saved
    old = saved.snapshot.checkout
    task, pr = _selectors(op)
    present = old.path.is_dir()
    recovery = continuity.resume(
        old.path if present else root,
        exact_checkout=present,
        branch=old.branch or old.head,
        task_id=task,
        pr=pr,
    )
    actual = recovery.checkpoint
    if op.work.uncertain and not saved.links.task:
        # Daily can hide a task from a previous tracker. Keep that link out of the response.
        actual = actual.model_copy(update={"links": WorkLinks(pr=actual.links.pr)})
    if actual != saved:
        raise ValueError(_CHANGED)
    return Outcome(
        message=saved.next_action or "Saved checkout",
        recovery=recovery.model_copy(update={"checkpoint": saved}),
        command=shlex.join(["cd", "--", str(old.path)]) if recovery.current else None,
    )


def continuation(op: Operation) -> str:
    """For a noninteractive or occupied terminal. Never execute this display string."""
    root = _root(op)
    task = op.work.task
    alias = op.control.project
    if op.control.kind == "status":
        assert task and op.work.suggestion
        return daily_views.command(alias, task, op.work.suggestion, op.work.pr_number)
    if op.control.kind == "start":
        assert task
        return (
            shlex.join(["cd", "--", str(root)])
            + " && "
            + shlex.join(["wade", "implement", "--", task.key.task_id])
        )
    row = _local(op)
    key, pr = _selectors(op)
    args = ["wade", "resume", "--repo", alias]
    if row.location.branch:
        args.extend(["--branch", row.location.branch])
    if pr:
        args.extend(["--pr", str(pr)])
    if key:
        args.extend(["--", key])
    return shlex.join(args)


def foreground(op: Operation, show: Callable[[Preview], None]) -> Outcome:
    """Use the same launch checks, terminal confirmations and controller as the CLI."""
    root = _root(op)
    task = op.work.task
    if op.control.kind == "status":
        assert task and op.work.suggestion
        message = task_status.update(
            op.control.project,
            task.key.task_id,
            op.work.suggestion,
            expected=task.key,
            expected_pr=op.work.pr_number,
            expected_work=op.work,
        )
        return Outcome(message=message)
    if op.control.kind == "start":
        assert task
        preview = delivery_preview.preview(root, task.key.task_id)
        if preview.key != task.key or (task.list_id and preview.list_id != task.list_id):
            raise ValueError(
                "The project and daily trackers disagree. Check the task before starting."
            )
        show(preview)
        result = flow.start(root, preview, continuation=continuation(op))
    else:
        result = flow.resume(_managed(op, root))
    return Outcome(message=result.message)

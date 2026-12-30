"""List personal tasks for branch links. Read and create project tasks for delivery."""

from __future__ import annotations

import hashlib
import re
import shlex
from contextlib import suppress
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.status import meaning
from wade.git.repo import GitError
from wade.models.activity import Registration
from wade.models.cockpit_launch import Ready, Selected
from wade.models.cockpit_tasks import (
    TASKS,
    AssignTask,
    CreateTask,
    ListTasks,
    OwnershipFilter,
    ReadTask,
    SaveOwnership,
    SnoozeResult,
    SnoozeTask,
    TaskCapabilities,
    TaskFilters,
    TaskList,
    TaskOptions,
    TaskOwnership,
    TaskPage,
    TaskRow,
)
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.job import Fact, TaskOperation
from wade.models.task import (
    Task,
    TaskState,
    format_task_ref,
    parse_dependency_refs,
    task_id_from_target,
)
from wade.models.task_creation import Assignment, TaskDraft
from wade.providers.daily import task_fact
from wade.services import (
    associations,
    board_status,
    cockpit_actions,
    cockpit_targets,
    daily_sources,
    delivery_preview,
    jobs,
    personal,
    project_setup,
    project_tasks,
    repo_groups,
    task_snoozes,
)
from wade.services.cockpit_targets import Offered
from wade.services.continuity import task_key
from wade.utils import safe_state

_FILTERS = "task-filters.json"


def _ownership_filter() -> OwnershipFilter:
    data = safe_state.read_state_file(Path.home(), personal.PERSONAL, _FILTERS)
    if data:
        with suppress(ValidationError):
            return TaskFilters.model_validate_json(data).ownership
    return "mine"


def _save_filter(request: SaveOwnership) -> TaskFilters:
    filters = TaskFilters(ownership=request.ownership)
    if not safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, _FILTERS, filters.model_dump_json().encode()
    ):
        raise ConfigError("Cannot save your Tasks ownership filter.")
    return filters


def _ownership(task: Task, viewer: str | None) -> TaskOwnership:
    people = task.assignees
    assigned = None
    if people == ():
        assigned = False
    elif viewer and people and (viewer in people or None not in people):
        assigned = viewer in people
    return TaskOwnership(
        assigned_to_me=assigned,
        created_by_me=task.creator == viewer if task.creator and viewer else None,
        unassigned=not people if people is not None else None,
    )


def _tracker(source: project_tasks.Project) -> str:
    provider = source.config.provider
    if provider.name == ProviderID.CLICKUP:
        return f"ClickUp list {provider.settings.get('list_id', '')}".rstrip()
    if provider.name == ProviderID.MARKDOWN:
        return "Markdown tasks"
    return f"GitHub · {source.scope}"


def _priority(task: Task) -> str | None:
    if task.priority:
        return task.priority.capitalize()
    for label in task.labels:
        if found := re.fullmatch(
            r"(?:priority:\s*)?(urgent|high|normal|medium|low|p[0-4])", label.name, re.I
        ):
            return found[1].capitalize()
    return None


def _board(
    source: project_tasks.Project, tasks: list[tuple[Task, TaskKey]]
) -> tuple[dict[str, str], bool]:
    board = source.config.provider.status_board
    if not board:
        return {}, False
    facts = tuple(task_fact(task, key) for task, key in tasks)
    try:
        rows = board_status.attach(
            source.root, board, facts, daily_sources.deadline_for(ProviderID.GITHUB, source.root)
        )
    except (GitError, OSError, ValueError):
        return {}, True  # The issues still have their own open or closed state.
    return {row.key.task_id: row.board_status for row in rows if row.board_status}, False


def _row(
    source: project_tasks.Project,
    task: Task,
    key: TaskKey,
    custom_id: str | None,
    board: dict[str, str],
    until: date | None = None,
    ownership: TaskOwnership | None = None,
) -> TaskRow:
    tracker = source.config.provider
    status = board.get(key.task_id) or task.native_status
    stage = None
    with suppress(ValueError):  # A conflicting mapping cannot decide the display color.
        stage = meaning(tracker, status or task.state.value)
    return TaskRow(
        id=key.task_id,
        label=custom_id or format_task_ref(key.task_id, tracker.name),
        title=task.title,
        state=task.state,
        status=status or task.state.value.replace("_", " ").capitalize(),
        stage=stage,
        priority=_priority(task),
        due=task.due,
        created=task.created_at,
        labels=tuple(label.name for label in task.labels),
        updated=task.updated_at,
        is_parent=task.is_parent or bool(task.subtask_ids) or task.has_open_children,
        is_subtask=task.is_subtask or bool(task.parent_id),
        snoozed_until=until,
        ownership=ownership,
        work=cockpit_actions.task_address(key),
    )


def _exact(source: project_tasks.Project, number: str) -> tuple[Task, TaskKey]:
    task, key, _, list_id = delivery_preview.resolve_task(
        source.checkout, source.config, number, extra=source.rules
    )
    provider = source.config.provider
    if key.task_id != number or (
        provider.name == ProviderID.CLICKUP and list_id != provider.settings.get("list_id")
    ):
        raise ConfigError("The task or list changed. Refresh Tasks.")
    return task, key


def _snoozed(
    source: project_tasks.Project, dates: dict[str, date], limit: int
) -> tuple[list[Task], bool]:
    # One ordinary batch usually covers everything. An old snooze can be far past it.
    if not dates:
        return [], False
    recent = project_tasks.tasks(source, "all", limit, hierarchy=True)
    by_id = {task.id: task for task in recent}
    found: list[Task] = []
    unavailable = False
    for number in sorted(dates, key=dates.__getitem__):
        if number in source.rules.tasks:
            continue
        task = by_id.get(number)
        if task is None:
            try:
                task, _ = _exact(source, number)
            except (ConfigError, ValueError, OSError):
                unavailable = True
                continue
        found.append(task)
        if len(found) >= limit:
            break
    return found, unavailable


def _snooze(project: Registration, request: SnoozeTask) -> SnoozeResult:
    with project_tasks.access(project.root, extra=personal.exclusions(project)) as source:
        task, key = _exact(source, request.task)
        if request.work != cockpit_actions.task_address(key):
            raise ConfigError("The tracker changed. Refresh Tasks.")
        days = {"tomorrow": 1, "week": 7, "restore": 0}[request.duration]
        if days and task.state == TaskState.CLOSED:
            raise ConfigError("This task is closed. Refresh Tasks.")
        cockpit_actions.verify_registration(project)
        return SnoozeResult(until=task_snoozes.change(source, key.task_id, days))


def _list(project: Registration, request: ListTasks) -> TaskList:
    # A branch link follows the personal tracker. Delivery follows the project.
    scope = repo_groups.bound_repository(project)
    repo = scope.repo if request.purpose == "link" else None
    with project_tasks.access(
        project.root, repo=repo, extra=personal.exclusions(project)
    ) as source:
        browse = request.purpose == "browse"
        dates = task_snoozes.active(source) if browse else {}
        unavailable = False
        if request.state == "snoozed":
            if not browse:
                raise ConfigError("Open Snoozed in Tasks to view these tasks.")
            found, unavailable = _snoozed(source, dates, request.limit + 1)
        else:
            skip = dates if request.state == "open" else {}
            found = project_tasks.tasks(
                source, request.state, request.limit + 1 + len(skip), hierarchy=browse
            )
            if browse:
                # ClickUp lists can report only the child side of each relationship.
                parents = {task.parent_id for task in found if task.parent_id}
                for task in found:
                    if task.id in parents:
                        task.is_parent = True
            found = [task for task in found if task.id not in skip]
        provider = source.config.provider
        visible = [
            (task, task_key(source.checkout, provider, task.id)) for task in found[: request.limit]
        ]
        board, missing = _board(source, visible) if browse else ({}, False)
        owners = browse and provider.name != ProviderID.MARKDOWN
        viewer = None
        if owners and any(t.creator or t.assignees for t, _ in visible):
            viewer = project_tasks.viewer(source)
        repo_groups.covered(scope)
        return TaskList(
            project=project.alias,
            tracker=_tracker(source),
            list_name=next((task.list_name for task, _ in visible if task.list_name), None),
            board_unavailable=missing,
            snoozed_unavailable=unavailable,
            ownership_filter=_ownership_filter() if browse else None,
            tasks=tuple(
                _row(
                    source,
                    task,
                    key,
                    task.custom_id,
                    board,
                    dates.get(key.task_id),
                    _ownership(task, viewer) if owners else None,
                )
                for task, key in visible
            ),
            more=len(found) > request.limit,
        )


def _read(project: Registration, request: ReadTask, offered: Offered) -> TaskPage:
    with project_tasks.access(project.root, extra=personal.exclusions(project)) as source:
        # The list shows a GitHub task as #42, so that is what someone types or pastes.
        typed = task_id_from_target(request.task.strip(), source.config.provider.name)
        task, key, custom_id, list_id = delivery_preview.resolve_task(
            source.checkout, source.config, typed
        )
        if not associations.allowed(key, custom_id, list_id, personal.exclusions(project)):
            raise ConfigError("This task is excluded.")
        board, _ = _board(source, [(task, key)])
        row = _row(
            source, task, key, custom_id, board, task_snoozes.active(source).get(key.task_id)
        )
        name = source.config.provider.name
        needs = parse_dependency_refs(task.body, name)["depends_on"]
        target = None
        if task.state != TaskState.CLOSED:
            target = offered.add(
                Selected(
                    project=project,
                    key=key,
                    custom_id=custom_id,
                    list_id=list_id,
                    subject=f"{row.label} · {task.title}",
                    work=row.work,
                )
            )
        return TaskPage(
            project=project.alias,
            tracker=_tracker(source),
            task=row,
            url=task.url,
            body=task.body,
            depends_on=tuple(format_task_ref(ref, name) for ref in needs),
            assignment=name == ProviderID.CLICKUP,
            target=target,
        )


def _create(project: Registration, draft: TaskDraft) -> Ready:
    draft = draft.model_copy(update={"title": draft.title.strip()})
    if not project_tasks.one_line(draft.title):
        raise ConfigError("Give the task a title on one line.")
    text = draft.model_dump_json()
    args = ["wade", "task", "create", "--title", draft.title]
    args.extend(project_tasks.create_args(draft.assignees))
    for label in draft.labels:
        args += ["--label", label]
    if draft.body:
        args += ["--body", draft.body]
    return Ready(
        request=TaskOperation(
            registration=project, order=hashlib.sha256(text.encode()).hexdigest()
        ),
        material=text,
        label="Create task",
        subject=draft.title,
        command=shlex.join(["cd", "--", str(project.root)]) + " && " + shlex.join(args),
    )


def _assign(project: Registration, request: AssignTask, offered: Offered) -> Ready:
    selected = offered.get(request.target)
    if (
        not selected
        or selected.project != project
        or selected.key.provider != ProviderID.CLICKUP
        or selected.plan
    ):
        raise ConfigError("Open this ClickUp task again before assigning it.")
    cockpit_targets.check(selected)
    args = project_tasks.assignment_args(request.assignment)
    if not args:
        raise ConfigError("Choose a ClickUp user to add or remove.")
    text = request.assignment.model_dump_json()
    command = ["wade", "task", "update", *args, "--", selected.key.task_id]
    return Ready(
        request=TaskOperation(
            registration=project,
            order=hashlib.sha256(text.encode()).hexdigest(),
            task=selected.key,
            custom_id=selected.custom_id,
            list_id=selected.list_id,
        ),
        material=text,
        label="Update assignees",
        subject=selected.subject,
        work=selected.work,
        command=shlex.join(["cd", "--", str(project.root)]) + " && " + shlex.join(command),
    )


def respond(
    repo: str | None, offered: Offered, body: bytes, *, offline: bool
) -> TaskList | TaskPage | SnoozeResult | TaskFilters | TaskCapabilities | Ready:
    try:
        request = TASKS.validate_json(body)
    except ValidationError:
        raise ConfigError("Check the task's fields and try again.") from None
    if offline:
        raise ConfigError("Run wade ui online to read or create tasks.")
    if isinstance(request, SaveOwnership):
        return _save_filter(request)
    project = cockpit_targets.place(repo, request.project, mark=request.mark)
    if isinstance(request, SnoozeTask):
        return _snooze(project, request)
    if isinstance(request, TaskOptions):
        # Personal registration alone is enough to draft, even without a project tracker.
        config = project_setup.preferred_settings(project.root, project.common_dir)
        return TaskCapabilities(
            assignment=config is not None and config.provider.name == ProviderID.CLICKUP
        )
    if isinstance(request, AssignTask):
        return _assign(project, request, offered)
    if isinstance(request, CreateTask):
        return _create(project, request.draft)
    if isinstance(request, ReadTask):
        return _read(project, request, offered)
    return _list(project, request)


def perform(op: TaskOperation) -> str:
    """Runs in the job. A task that may exist already is never created again on its own."""
    cockpit_actions.verify_registration(op.registration)
    material = jobs.material(op.order)
    rules = personal.exclusions(op.registration)
    with project_tasks.access(op.registration.root, extra=rules) as source:
        if op.task:
            assignment = Assignment.model_validate_json(material)
            project_tasks.update(
                source,
                op.task.task_id,
                None,
                None,
                assignment=assignment,
                expected=(op.task, op.custom_id, op.list_id),
            )
            return f"Updated assignees for {op.task.task_id}"
        draft = TaskDraft.model_validate_json(material)
        lines = {
            "Task": draft.title,
            "Tracker": _tracker(source),
            "Labels": ", ".join(draft.labels),
            "Description": draft.body,
        }
        jobs.show(tuple(Fact(label=k, value=v) for k, v in lines.items() if v))
        task = project_tasks.create(
            source, draft.title, draft.body, list(draft.labels), assignees=draft.assignees
        )
        name = format_task_ref(task.id, source.config.provider.name)
    return f"Created {name} · {task.title}"

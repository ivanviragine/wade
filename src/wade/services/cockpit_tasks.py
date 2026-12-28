"""List personal tasks for branch links. Read and create project tasks for delivery."""

from __future__ import annotations

import hashlib
import re
import shlex
from contextlib import suppress

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.status import meaning
from wade.git.repo import GitError
from wade.models.activity import Registration
from wade.models.cockpit_launch import Ready, Selected
from wade.models.cockpit_tasks import (
    TASKS,
    CreateTask,
    ListTasks,
    ReadTask,
    TaskList,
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
from wade.models.task_creation import TaskDraft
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
    project_tasks,
    repo_groups,
)
from wade.services.cockpit_targets import Offered
from wade.services.continuity import task_key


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
            source.root, board, facts, daily_sources.deadline_for(ProviderID.GITHUB)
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
        work=cockpit_actions.task_address(key),
    )


def _list(project: Registration, request: ListTasks) -> TaskList:
    # A branch link follows the personal tracker. Delivery follows the project.
    scope = repo_groups.bound_repository(project)
    repo = scope.repo if request.purpose == "link" else None
    with project_tasks.access(
        project.root, repo=repo, extra=personal.exclusions(project)
    ) as source:
        found = project_tasks.tasks(source, request.state, request.limit + 1)
        provider = source.config.provider
        visible = [
            (task, task_key(source.checkout, provider, task.id)) for task in found[: request.limit]
        ]
        board, missing = _board(source, visible) if request.purpose == "browse" else ({}, False)
        repo_groups.covered(scope)
        return TaskList(
            project=project.alias,
            tracker=_tracker(source),
            list_name=next((task.list_name for task, _ in visible if task.list_name), None),
            board_unavailable=missing,
            tasks=tuple(_row(source, task, key, task.custom_id, board) for task, key in visible),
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
        row = _row(source, task, key, custom_id, board)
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
            target=target,
        )


def _create(project: Registration, draft: TaskDraft) -> Ready:
    draft = draft.model_copy(update={"title": draft.title.strip()})
    if not project_tasks.one_line(draft.title):
        raise ConfigError("Give the task a title on one line.")
    text = draft.model_dump_json()
    args = ["wade", "task", "create", "--title", draft.title]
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


def respond(
    repo: str | None, offered: Offered, body: bytes, *, offline: bool
) -> TaskList | TaskPage | Ready:
    try:
        request = TASKS.validate_json(body)
    except ValidationError:
        raise ConfigError("Check the task's fields and try again.") from None
    if offline:
        raise ConfigError("Run wade ui online to read or create tasks.")
    project = cockpit_targets.place(repo, request.project, mark=request.mark)
    if isinstance(request, CreateTask):
        return _create(project, request.draft)
    if isinstance(request, ReadTask):
        return _read(project, request, offered)
    return _list(project, request)


def perform(op: TaskOperation) -> str:
    """Runs in the job. A task that may exist already is never created again on its own."""
    cockpit_actions.verify_registration(op.registration)
    draft = TaskDraft.model_validate_json(jobs.material(op.order))
    rules = personal.exclusions(op.registration)
    with project_tasks.access(op.registration.root, extra=rules) as source:
        lines = {
            "Task": draft.title,
            "Tracker": _tracker(source),
            "Labels": ", ".join(draft.labels),
            "Description": draft.body,
        }
        jobs.show(tuple(Fact(label=k, value=v) for k, v in lines.items() if v))
        task = project_tasks.create(source, draft.title, draft.body, list(draft.labels))
        name = format_task_ref(task.id, source.config.provider.name)
    return f"Created {name} · {task.title}"

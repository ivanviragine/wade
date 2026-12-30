"""Browser requests and views for a repository's tasks."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.activity import Alias
from wade.models.recipe import Settings
from wade.models.task import TaskState
from wade.models.task_creation import Assignment, TaskDraft

OwnershipFilter = Literal["all", "assigned", "created", "mine", "unassigned"]


class TaskFilters(Settings):
    ownership: OwnershipFilter


class SaveOwnership(TaskFilters):
    action: Literal["ownership"]


class TaskOwnership(Settings):
    assigned_to_me: bool | None
    created_by_me: bool | None
    unassigned: bool | None


class TaskRepository(Settings):
    project: Alias
    mark: str = Field(pattern=r"^[a-f0-9]{8}$")


class ListTasks(TaskRepository):
    action: Literal["list"]
    state: Literal["open", "closed", "all", "snoozed"] = "open"
    purpose: Literal["project", "link", "browse"] = "project"
    limit: int = Field(50, ge=1, le=250, strict=True)


class ReadTask(TaskRepository):
    """Any exact ID, including an older task or a subtask that no list shows."""

    action: Literal["read"]
    task: str = Field(min_length=1, max_length=200)


class SnoozeTask(TaskRepository):
    action: Literal["snooze"]
    task: str = Field(min_length=1, max_length=200)
    work: str = Field(pattern=r"^[a-f0-9]{16}$")
    duration: Literal["tomorrow", "week", "restore"]


class Snoozes(Settings):
    # Per checkout and tracker, only exact task IDs and their local return dates.
    dates: dict[str, dict[str, date]] = Field(default_factory=dict)


class SnoozeResult(Settings):
    until: date | None


class TaskOptions(TaskRepository):
    action: Literal["options"]


class TaskCapabilities(Settings):
    assignment: bool


class AssignTask(TaskRepository):
    action: Literal["assign"]
    target: str = Field(pattern=r"^[a-f0-9]{32}$")
    assignment: Assignment


class CreateTask(TaskRepository):
    action: Literal["create"]
    draft: TaskDraft


TaskRequest = Annotated[
    ListTasks | ReadTask | CreateTask | AssignTask | TaskOptions | SnoozeTask | SaveOwnership,
    Field(discriminator="action"),
]
TASKS = TypeAdapter[TaskRequest](TaskRequest)


class TaskRow(Settings):
    id: str
    label: str  # The ID as the tracker writes it.
    title: str
    state: TaskState
    labels: tuple[str, ...]
    status: str
    stage: str | None
    priority: str | None
    due: date | None
    created: AwareDatetime | None
    updated: AwareDatetime | None
    is_parent: bool = False
    is_subtask: bool = False
    snoozed_until: date | None = None
    ownership: TaskOwnership | None = None
    work: str  # The address of its page in Today, when it has one.


class TaskList(Settings):
    project: Alias
    tracker: str
    list_name: str | None = None
    board_unavailable: bool = False
    snoozed_unavailable: bool = False
    ownership_filter: OwnershipFilter | None = None
    tasks: tuple[TaskRow, ...]
    more: bool


class TaskPage(Settings):
    project: Alias
    tracker: str
    task: TaskRow
    url: str | None
    body: str
    depends_on: tuple[str, ...]
    assignment: bool = False
    target: str | None  # Selects this exact task for a plan or a launch while it is open.

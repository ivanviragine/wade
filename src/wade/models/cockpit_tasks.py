"""Browser requests and views for a repository's tasks."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.activity import Alias
from wade.models.recipe import Settings
from wade.models.task import TaskState
from wade.models.task_creation import TaskDraft


class TaskRepository(Settings):
    project: Alias
    mark: str = Field(pattern=r"^[a-f0-9]{8}$")


class ListTasks(TaskRepository):
    action: Literal["list"]
    state: Literal["open", "closed", "all"] = "open"
    purpose: Literal["project", "link", "browse"] = "project"
    limit: int = Field(50, ge=1, le=250, strict=True)


class ReadTask(TaskRepository):
    """Any exact ID, including an older task or a subtask that no list shows."""

    action: Literal["read"]
    task: str = Field(min_length=1, max_length=200)


class CreateTask(TaskRepository):
    action: Literal["create"]
    draft: TaskDraft


TaskRequest = Annotated[ListTasks | ReadTask | CreateTask, Field(discriminator="action")]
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
    work: str  # The address of its page in Today, when it has one.


class TaskList(Settings):
    project: Alias
    tracker: str
    list_name: str | None = None
    board_unavailable: bool = False
    tasks: tuple[TaskRow, ...]
    more: bool


class TaskPage(Settings):
    project: Alias
    tracker: str
    task: TaskRow
    url: str | None
    body: str
    depends_on: tuple[str, ...]
    target: str | None  # Selects this exact task for a plan or a launch while it is open.

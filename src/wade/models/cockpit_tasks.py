"""Browser requests and views for a repository's tasks."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter

from wade.models.activity import Alias
from wade.models.recipe import Settings
from wade.models.task import TaskState


class ListTasks(Settings):
    action: Literal["list"]
    project: Alias
    state: Literal["open", "closed", "all"] = "open"


class ReadTask(Settings):
    """Any exact ID, including an older task or a subtask that no list shows."""

    action: Literal["read"]
    project: Alias
    task: str = Field(min_length=1, max_length=200)


class TaskDraft(Settings):
    title: str = Field(min_length=1, max_length=256)
    body: str = Field("", max_length=64_000)
    labels: tuple[Annotated[str, Field(min_length=1, max_length=100)], ...] = Field(
        (), max_length=20
    )


class CreateTask(Settings):
    action: Literal["create"]
    project: Alias
    draft: TaskDraft


TaskRequest = Annotated[ListTasks | ReadTask | CreateTask, Field(discriminator="action")]
TASKS = TypeAdapter[TaskRequest](TaskRequest)


class TaskRow(Settings):
    id: str
    label: str  # The ID as the tracker writes it.
    title: str
    state: TaskState
    labels: tuple[str, ...]
    updated: AwareDatetime | None
    work: str  # The address of its page in Today, when it has one.


class TaskList(Settings):
    project: Alias
    tracker: str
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

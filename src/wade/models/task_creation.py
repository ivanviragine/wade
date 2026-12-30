"""Task assignment choices, drafts and the exact preview shown in a conversation."""

from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, Field, model_validator

from wade.models.activity import Alias
from wade.models.config import ProviderID
from wade.models.recipe import Settings

# Keep "me" until the project tracker is known. Only user IDs become numbers.
Assignees = tuple[Annotated[str, Field(pattern=r"^(me|[1-9][0-9]{0,18})$")], ...]


class Assignment(Settings):
    add: Assignees = ()
    remove: Assignees = ()
    clear: bool = False

    @model_validator(mode="after")
    def _check(self) -> Assignment:
        if self.clear and (self.add or self.remove):
            raise ValueError("Use --unassigned separately from individual assignees.")
        return self


class TaskContents(Settings):
    title: str = Field(min_length=1, max_length=256)
    body: str = Field("", max_length=64_000)
    labels: tuple[Annotated[str, Field(min_length=1, max_length=100)], ...] = Field(
        (), max_length=20
    )


class TaskDraft(TaskContents):
    # Omitted uses the tracker default. An explicit empty list requests no assignees.
    assignees: Assignees | None = Field(None, exclude_if=lambda value: value is None)


class TaskPreview(Settings):
    project: Alias
    provider: ProviderID
    destination: str
    list_id: str | None
    draft: TaskDraft
    assignee_ids: tuple[int, ...] | None = Field(None, exclude_if=lambda value: value is None)
    expires: AwareDatetime


class PreviewKey(Settings):
    """Only a digest and expiry live on disk. Neither grants consent."""

    id: str
    expires: AwareDatetime

"""The contents of one new task, and the exact preview shown in a conversation."""

from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, Field

from wade.models.activity import Alias
from wade.models.config import ProviderID
from wade.models.recipe import Settings


class TaskDraft(Settings):
    title: str = Field(min_length=1, max_length=256)
    body: str = Field("", max_length=64_000)
    labels: tuple[Annotated[str, Field(min_length=1, max_length=100)], ...] = Field(
        (), max_length=20
    )


class TaskPreview(Settings):
    project: Alias
    provider: ProviderID
    destination: str
    list_id: str | None
    draft: TaskDraft


class PreviewKey(Settings):
    """Keep the single-use ID separate from the content of the draft."""

    id: str
    digest: str | None = None
    expires: AwareDatetime | None = Field(None, exclude_if=lambda v: v is None)  # Legacy

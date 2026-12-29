"""Typed data shared by project configuration previews, the skill, and the cockpit."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from crossby.models.ai import AIToolID, EffortLevel
from pydantic import Field, JsonValue

from wade.models.recipe import ModelChoice, Settings
from wade.models.task import Complexity


class ToolDefaults(Settings):
    tool: AIToolID
    installed: bool
    models: dict[Complexity, ModelChoice]


class ToolChoices(Settings):
    """What a picker can offer for one tool. An unlisted model ID stays allowed."""

    installed: bool
    supports_model: bool
    efforts: tuple[EffortLevel, ...]  # For a model the list does not have.
    default_efforts: tuple[EffortLevel, ...]  # When the tool picks the model.
    models: dict[str, tuple[EffortLevel, ...]]  # Each listed model and what it takes.


class Configuration(Settings):
    root: Path
    revision: str
    existing: bool
    default_branch: str | None
    settings: dict[str, JsonValue]
    tools: tuple[ToolDefaults, ...]


class Edit(Settings):
    revision: str | None = None
    patch: dict[str, JsonValue]


class Proposal(Settings):
    revision: str
    content: str
    session: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")


class Comparison(Settings):
    id: str
    diff: str
    command: str


class DirectoryQuery(Settings):
    workspace: str | None = Field(None, min_length=1)
    space: str | None = Field(None, min_length=1)
    list_id: str | None = Field(None, min_length=1)


class DirectoryItem(Settings):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    folder: str | None = None
    type: str | None = None


class Directory(Settings):
    kind: Literal["workspaces", "spaces", "lists", "statuses"]
    items: tuple[DirectoryItem, ...]

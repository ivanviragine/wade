"""The subset of DALE v1 records used in a one-time personal import."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict, Field, StrictInt

from wade.models.activity import Evidence, ReportFormat
from wade.models.continuity import Checkpoint


class Filters(BaseModel):
    # An unknown rule may restrict access. Never drop it silently.
    model_config = ConfigDict(extra="forbid")
    folders: tuple[str, ...] = Field((), alias="localFolders")
    repositories: tuple[str, ...] = Field((), alias="githubRepositories")
    tasks: tuple[str, ...] = Field((), alias="clickupTasks")
    lists: tuple[str, ...] = Field((), alias="clickupLists")


class Settings(BaseModel):
    enabled: bool = True
    repository: str | None = Field(
        None,
        validation_alias=AliasChoices(
            AliasPath("tracker", "github", "repository"), AliasPath("tracker", "github", "repo")
        ),
    )
    exclusions: Filters = Filters()


class Reference(BaseModel):
    provider: Literal["markdown", "github", "clickup"]
    key: str = Field(min_length=1)


class Entry(BaseModel):
    version: Literal[1] = Field(alias="schemaVersion")
    repo: Path
    worktree: Path | None = None
    branch: str | None = Field(min_length=1, max_length=1024)
    task: Reference | None = Field(None, alias="taskRef")


class Entity(BaseModel):
    type: str
    number: StrictInt | None = Field(None, gt=0)
    repository: str | None = None
    sha: str | None = None


class Details(BaseModel):
    path: Path | None = None
    outcome: str | None = None


class Event(Entry):
    id: str
    ts: StrictInt = Field(ge=0)
    kind: str
    source: str
    tool: str | None = None
    entity: Entity | None = None
    evidence: Details
    repository: str | None = None


class Paths(BaseModel):
    paths: tuple[str, ...]
    count: StrictInt = Field(ge=0)


class Handoff(Entry):
    at: StrictInt = Field(alias="parkedAt", ge=0)
    head: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    dirty: dict[Literal["staged", "unstaged", "untracked"], Paths] | None = None
    next_step: str = Field(alias="nextStep", pattern=r"\S", max_length=2000)


class Preview(BaseModel):
    projects: tuple[str, ...]
    since: date
    until: date
    events: list[Evidence] = []
    checkpoints: list[Checkpoint] = []
    standup_format: ReportFormat | None = None
    notices: dict[str, int] = {}

    def note(self, reason: str) -> None:
        self.notices[reason] = self.notices.get(reason, 0) + 1

    @property
    def changes(self) -> bool:
        return bool(self.events or self.checkpoints or self.standup_format)

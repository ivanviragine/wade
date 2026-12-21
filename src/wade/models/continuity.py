"""Local checkout facts and explicitly verified links for work across tools."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from wade.models.config import ProviderID


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TaskKey(_Record):
    """A tracker ID is exact and meaningful only within its provider scope."""

    provider: ProviderID
    scope: str = Field(min_length=1)
    task_id: str = Field(min_length=1)


class PullRequestKey(_Record):
    """Repository includes the GitHub host, owner and repository name."""

    repository: str = Field(min_length=1)
    number: int = Field(strict=True, gt=0)


class WorkLinks(_Record):
    task: TaskKey | None = None
    pr: PullRequestKey | None = None


class Checkout(_Record):
    common_dir: Path
    path: Path
    repository: str | None
    branch: str | None
    head: str | None


class ChangedPath(_Record):
    path: str
    status: str
    original_path: str | None = None


class Snapshot(_Record):
    checkout: Checkout
    changes: tuple[ChangedPath, ...]
    omitted_paths: int = Field(default=0, ge=0)


class Checkpoint(_Record):
    version: Literal[1] = 1
    saved_at: AwareDatetime
    delivery_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    automatic_step: bool = False
    imported_from: Literal["dale"] | None = None
    snapshot: Snapshot
    links: WorkLinks = WorkLinks()
    next_action: str | None = None
    last_check: str | None = None


class Recovery(_Record):
    checkpoint: Checkpoint
    current: Snapshot | None
    notices: tuple[str, ...]

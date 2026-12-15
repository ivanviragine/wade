"""Personal registration and metadata-only activity records."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

Host = Literal["claude", "codex", "cursor"]
Alias = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Exclusions(_Record):
    paths: tuple[str, ...] = ()
    branches: tuple[str, ...] = ()
    tasks: tuple[str, ...] = ()
    lists: tuple[str, ...] = ()


class Registration(_Record):
    alias: Alias
    root: Path
    common_dir: Path
    hooks: bool = True
    exclude: Exclusions = Exclusions()


class HostInstall(_Record):
    host: Host
    file: Path
    command: str


class Registry(_Record):
    enabled: bool = True
    projects: tuple[Registration, ...] = ()
    installed: tuple[HostInstall, ...] = ()


class PersonalChange(_Record):
    before: Registry
    after: Registry
    notices: tuple[str, ...] = ()


class Location(_Record):
    """Branch or detached commit as observed at the time of an event."""

    common_dir: Path
    path: Path
    branch: str | None
    head: str | None = None


class Evidence(_Record):
    kind: Literal["start", "edit", "pr_action", "stop", "commit"]
    at: AwareDatetime
    location: Location
    source: Literal["claude", "codex", "cursor", "git"]
    paths: tuple[str, ...] = ()
    pr: int | None = Field(None, gt=0)


class ImportReport(_Record):
    events: tuple[Evidence, ...]
    notices: tuple[str, ...] = ()
    dry_run: bool
